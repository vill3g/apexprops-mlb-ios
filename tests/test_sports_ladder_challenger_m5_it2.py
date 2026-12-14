"""
Empirical Re-evaluation & Stress-Testing Harness for M5 Challenger Iteration 2.
Directly verifies the remediation of Defects 1, 2, 3, and 4 in:
- backend.sports_engine.ladder_manager
- backend.sports_engine.ladder_picker
"""

import os
import math
import sqlite3
import pytest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from unittest.mock import patch

from backend.sports_engine.ladder_manager import LadderManager
import backend.sports_engine.ladder_manager as ladder_manager_module
from backend.sports_engine.ladder_picker import LadderPicker, MAX_COMBINED_PRICE


@pytest.fixture
def eval_isolated_db(tmp_path, monkeypatch):
    """Provides a fresh isolated SQLite DB for re-evaluation testing."""
    test_db = tmp_path / "test_eval_challenger_m5_it2.db"
    monkeypatch.setattr("backend.sports_engine.ladder_manager.DB_PATH", str(test_db))
    ladder_manager_module.DB_PATH = str(test_db)
    ladder_manager_module.init_ladder_db()
    return str(test_db)


class TestDefect1StakeRetentionReEvaluation:
    """Deep verification of Defect 1: Stake retention and mutation safety."""

    def test_custom_stake_preserved_on_default_call(self, eval_isolated_db):
        uid = 501
        # Set custom stake $25.00
        created = LadderManager.reset_challenge(user_id=uid, starting_stake=25.0)
        assert created["starting_stake"] == 25.0
        assert created["current_bankroll"] == 25.0

        # Call get_or_create_active_challenge without args (default starting_stake is None)
        active = LadderManager.get_or_create_active_challenge(user_id=uid)
        assert active["starting_stake"] == 25.0
        assert active["current_bankroll"] == 25.0

    def test_custom_stake_preserved_with_explicit_none(self, eval_isolated_db):
        uid = 502
        created = LadderManager.reset_challenge(user_id=uid, starting_stake=50.0)
        active = LadderManager.get_or_create_active_challenge(user_id=uid, starting_stake=None)
        assert active["starting_stake"] == 50.0
        assert active["current_bankroll"] == 50.0

    def test_custom_stake_updated_at_step1_pending_when_explicitly_requested(self, eval_isolated_db):
        uid = 503
        created = LadderManager.reset_challenge(user_id=uid, starting_stake=10.0)
        assert created["starting_stake"] == 10.0

        # User changes mind before execution: sets stake to $35.00
        updated = LadderManager.get_or_create_active_challenge(user_id=uid, starting_stake=35.0)
        assert updated["starting_stake"] == 35.0
        assert updated["current_bankroll"] == 35.0
        assert updated["target_payout"] == round(35.0 * (1.78 ** 10), 2)

        steps = LadderManager.get_ladder_steps(updated["challenge_id"])
        step1 = next(s for s in steps if s["step_number"] == 1)
        assert step1["wager"] == 35.0
        assert step1["potential_payout"] == round(35.0 * 1.78, 2)

    def test_stake_not_mutated_if_step1_is_already_active(self, eval_isolated_db):
        uid = 504
        created = LadderManager.reset_challenge(user_id=uid, starting_stake=20.0)
        chal_id = created["challenge_id"]

        # Mark step 1 as ACTIVE
        LadderManager.save_step(
            challenge_id=chal_id,
            step_number=1,
            wager=20.0,
            combined_odds=0.56,
            potential_payout=35.6,
            legs=[{"ticker": "LEG_1"}],
            status="ACTIVE",
            executed_order_id="order_504",
        )

        # Attempt to change stake while in flight
        active = LadderManager.get_or_create_active_challenge(user_id=uid, starting_stake=50.0)
        # Should NOT overwrite in-flight active step or challenge bankroll
        assert active["starting_stake"] == 20.0
        assert active["current_bankroll"] == 20.0

    def test_fresh_creation_defaults_to_10_when_stake_is_none(self, eval_isolated_db):
        uid = 505
        # Fresh user, no prior challenge
        chal = LadderManager.get_or_create_active_challenge(user_id=uid, starting_stake=None)
        assert chal["starting_stake"] == 10.0
        assert chal["current_bankroll"] == 10.0
        assert chal["target_payout"] == round(10.0 * (1.78 ** 10), 2)


class TestDefect2ZeroDivisionReEvaluation:
    """Deep verification of Defect 2: ZeroDivisionError prevention."""

    def test_price_zero_returns_none(self):
        now = datetime.now(ZoneInfo("America/New_York"))
        cands = [
            {"ticker": "A", "team": "Team A", "side": "YES", "price": 0.0, "confidence": 80.0, "start_dt": now, "sport": "SOC", "prop_type": "Floor Totals", "game_key": "GK_A"},
            {"ticker": "B", "team": "Team B", "side": "YES", "price": 0.0, "confidence": 80.0, "start_dt": now, "sport": "SOC", "prop_type": "Floor Totals", "game_key": "GK_B"},
        ]
        result = LadderPicker.assemble_step_parlay(cands, target_wager=10.0)
        assert result is None

    def test_single_zero_price_with_valid_candidate_returns_none(self):
        now = datetime.now(ZoneInfo("America/New_York"))
        cands = [
            {"ticker": "A", "team": "Team A", "side": "YES", "price": 0.75, "confidence": 80.0, "start_dt": now, "sport": "SOC", "prop_type": "Floor Totals", "game_key": "GK_A"},
            {"ticker": "B", "team": "Team B", "side": "YES", "price": 0.0, "confidence": 80.0, "start_dt": now, "sport": "SOC", "prop_type": "Floor Totals", "game_key": "GK_B"},
        ]
        result = LadderPicker.assemble_step_parlay(cands, target_wager=10.0)
        # 0.75 * 0.0 = 0.0 -> must safely return None
        assert result is None

    def test_three_legs_with_zero_price_returns_none(self):
        now = datetime.now(ZoneInfo("America/New_York"))
        cands = [
            {"ticker": "A", "team": "Team A", "side": "YES", "price": 0.80, "confidence": 80.0, "start_dt": now, "sport": "SOC", "prop_type": "Floor Totals", "game_key": "GK_A"},
            {"ticker": "B", "team": "Team B", "side": "YES", "price": 0.80, "confidence": 80.0, "start_dt": now, "sport": "SOC", "prop_type": "Floor Totals", "game_key": "GK_B"},
            {"ticker": "C", "team": "Team C", "side": "YES", "price": 0.0, "confidence": 80.0, "start_dt": now, "sport": "SOC", "prop_type": "Floor Totals", "game_key": "GK_C"},
        ]
        result = LadderPicker.assemble_step_parlay(cands, target_wager=10.0)
        assert result is None

    def test_valid_positive_boundary_prices(self):
        now = datetime.now(ZoneInfo("America/New_York"))
        # 2 legs: 0.75 * 0.75 = 0.5625 <= 0.5714 -> valid
        cands = [
            {"ticker": "A", "team": "Team A", "side": "YES", "price": 0.75, "confidence": 80.0, "start_dt": now, "sport": "SOC", "prop_type": "Floor Totals", "game_key": "GK_A"},
            {"ticker": "B", "team": "Team B", "side": "YES", "price": 0.75, "confidence": 80.0, "start_dt": now, "sport": "SOC", "prop_type": "Floor Totals", "game_key": "GK_B"},
        ]
        result = LadderPicker.assemble_step_parlay(cands, target_wager=10.0)
        assert result is not None
        assert result["combined_price"] == 0.5625
        assert result["profit_pct"] == round(((1.0 - 0.5625) / 0.5625) * 100.0, 1)
        assert result["projected_payout"] == round(10.0 / 0.5625, 2)


class TestDefect3MissingKeysReEvaluation:
    """Deep verification of Defect 3: KeyError resilience on candidate dictionaries."""

    def test_minimal_keys_candidate_payload(self):
        now = datetime.now(ZoneInfo("America/New_York"))
        cands = [
            {
                "ticker": "MIN_1",
                "team": "Team A",
                "side": "YES",
                "price": 0.74,
                "confidence": 78.0,
                "start_dt": now,
                "sport": "NBA",
                "prop_type": "Floor Totals",
                # Omitted: event_ticker, line, matchup, game_key, odds_pct, priority_tier, start_time_iso
            },
            {
                "ticker": "MIN_2",
                "team": "Team B",
                "side": "YES",
                "price": 0.74,
                "confidence": 82.0,
                "start_dt": now,
                "sport": "SOC",
                "prop_type": "Milestone Props",
                # Omitted: event_ticker, line, matchup, game_key, odds_pct, priority_tier, start_time_iso
            },
        ]

        ticket = LadderPicker.assemble_step_parlay(cands, target_wager=25.0)
        assert ticket is not None
        assert len(ticket["legs"]) == 2

        tickers_in_ticket = {leg["ticker"] for leg in ticket["legs"]}
        assert tickers_in_ticket == {"MIN_1", "MIN_2"}

        for leg in ticket["legs"]:
            assert leg["event_ticker"] in ("MIN_1", "MIN_2")  # Fallback to ticker
            assert leg["line"] in ("Floor Line", "Over 7.5", "") or isinstance(leg["line"], str)
            assert isinstance(leg["matchup"], str)
            assert leg["priority_tier"] in (1, 2, 3)
            assert leg["odds_pct"] == 74
            assert leg["game_key"] != ""

    def test_strike_details_fallback_for_line(self):
        now = datetime.now(ZoneInfo("America/New_York"))
        cands = [
            {
                "ticker": "STK_1",
                "team": "Team A",
                "side": "YES",
                "price": 0.75,
                "confidence": 80.0,
                "start_dt": now,
                "sport": "MLB",
                "prop_type": "Floor Totals",
                "strike_details": "Over 7.5",
                "title": "Yankees vs Red Sox",
            },
            {
                "ticker": "STK_2",
                "team": "Team B",
                "side": "YES",
                "price": 0.75,
                "confidence": 80.0,
                "start_dt": now,
                "sport": "NHL",
                "prop_type": "Floor Totals",
                "strike_details": "Over 4.5",
                "title": "Bruins vs Leafs",
            },
        ]
        ticket = LadderPicker.assemble_step_parlay(cands, target_wager=10.0)
        assert ticket is not None
        lines = {l["line"] for l in ticket["legs"]}
        matchups = {l["matchup"] for l in ticket["legs"]}
        assert "Over 7.5" in lines
        assert "Over 4.5" in lines
        assert "Yankees vs Red Sox" in matchups
        assert "Bruins vs Leafs" in matchups


class TestDefect4SubpennyFloatPrecisionReEvaluation:
    """Deep verification of Defect 4: Sub-penny float precision and consistency."""

    @pytest.mark.parametrize("input_stake,expected_rounded", [
        (13.3789, 13.38),
        (25.004, 25.00),
        (25.016, 25.02),
        (9.999, 10.00),
        (1.23456, 1.23),
        (99.999, 100.00),
    ])
    def test_subpenny_stakes_in_reset_challenge(self, eval_isolated_db, input_stake, expected_rounded):
        uid = int(input_stake * 100)
        chal = LadderManager.reset_challenge(user_id=uid, starting_stake=input_stake)

        # Check in returned dict
        assert chal["starting_stake"] == expected_rounded
        assert chal["current_bankroll"] == expected_rounded
        expected_target = round(expected_rounded * (1.78 ** 10), 2)
        assert chal["target_payout"] == expected_target

        # Check directly in SQLite database
        steps = LadderManager.get_ladder_steps(chal["challenge_id"])
        assert len(steps) >= 1
        step1 = steps[0]
        assert step1["wager"] == expected_rounded
        assert step1["potential_payout"] == round(expected_rounded * 1.78, 2)

    def test_subpenny_stakes_in_save_challenge(self, eval_isolated_db):
        uid = 901
        chal = LadderManager.save_challenge(
            challenge_id="chal_subpenny_save",
            user_id=uid,
            starting_stake=17.7777,
            current_bankroll=17.7777,
        )
        assert chal["starting_stake"] == 17.78
        assert chal["current_bankroll"] == 17.78
        assert chal["target_payout"] == round(17.78 * (1.78 ** 10), 2)
