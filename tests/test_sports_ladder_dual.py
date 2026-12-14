"""
Unit and Integration Tests for Concurrent Dual Sports Ladders (Standard & 3-Hour Speedrun).
Tests concurrent state management, independent resets, candidate selection, and API endpoints.
"""

import pytest
import sqlite3
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from backend.sports_engine.ladder_manager import LadderManager, _get_connection
from backend.sports_engine.ladder_picker import (
    LadderPicker,
    is_futures_or_period,
    is_futures_only,
    get_prop_duration_hours,
    SPEEDRUN_MAX_COMBINED_PRICE,
)
from backend.sports_engine.ladder_executor import LadderExecutor


class TestDualLadderDatabaseAndManager:
    """Tests SQLite schema and LadderManager dual-ladder isolation."""

    def test_schema_has_ladder_type_column(self):
        with _get_connection() as conn:
            cur = conn.cursor()
            cur.execute("PRAGMA table_info(sports_ladder_challenge)")
            columns = [c[1] for c in cur.fetchall()]
            assert "ladder_type" in columns, "ladder_type column must exist in sports_ladder_challenge"

    def test_user7_standard_ladder_preserved(self):
        """User 7's existing Standard ladder on Step 2 ($4.83) must remain active and untainted."""
        chal = LadderManager.get_active_challenge(7, "STANDARD")
        assert chal is not None, "User 7 must have an active Standard ladder"
        assert chal["current_step"] == 2
        assert chal["current_bankroll"] == 4.83
        assert chal["ladder_type"] == "STANDARD"

    def test_concurrent_speedrun_creation_isolation(self):
        """Creating or fetching a Speedrun ladder for User 999 does not interfere with Standard ladder."""
        test_uid = 999
        # Reset any existing test challenges
        LadderManager.reset_challenge(test_uid, "STANDARD", starting_stake=10.0)
        LadderManager.reset_challenge(test_uid, "SPEEDRUN_3H", starting_stake=25.0)

        all_chals = LadderManager.get_all_active_challenges(test_uid)
        assert all_chals["STANDARD"] is not None
        assert all_chals["SPEEDRUN_3H"] is not None

        assert all_chals["STANDARD"]["ladder_type"] == "STANDARD"
        assert all_chals["STANDARD"]["starting_stake"] == 10.0
        assert all_chals["STANDARD"]["current_bankroll"] == 10.0

        assert all_chals["SPEEDRUN_3H"]["ladder_type"] == "SPEEDRUN_3H"
        assert all_chals["SPEEDRUN_3H"]["starting_stake"] == 25.0
        assert all_chals["SPEEDRUN_3H"]["current_bankroll"] == 25.0

    def test_independent_reset_does_not_affect_other_ladder(self):
        """Resetting SPEEDRUN_3H must leave STANDARD completely unchanged."""
        test_uid = 999
        # Simulate progress on STANDARD
        std_chal = LadderManager.get_active_challenge(test_uid, "STANDARD")
        LadderManager.save_challenge(
            challenge_id=std_chal["challenge_id"],
            user_id=test_uid,
            ladder_type="STANDARD",
            status="WON_STEP",
            current_step=4,
            starting_stake=10.0,
            current_bankroll=56.20,
        )

        # Reset SPEEDRUN_3H
        reset_spd = LadderManager.reset_challenge(test_uid, "SPEEDRUN_3H", starting_stake=50.0)
        assert reset_spd["ladder_type"] == "SPEEDRUN_3H"
        assert reset_spd["current_step"] == 1
        assert reset_spd["current_bankroll"] == 50.0

        # Verify STANDARD is still on Step 4 with $56.20!
        std_after = LadderManager.get_active_challenge(test_uid, "STANDARD")
        assert std_after["challenge_id"] == std_chal["challenge_id"]
        assert std_after["current_step"] == 4
        assert std_after["current_bankroll"] == 56.20


class TestSpeedrunPickerLogic:
    """Tests 3-Hour speedrun candidate filtering and parlay assembly."""

    def test_futures_filter_differences(self):
        """
        is_futures_or_period purges 1H/1P period props.
        is_futures_only ALLOWS 1H/1P period props while still rejecting season futures.
        """
        period_prop = {
            "title": "Manchester City vs Chelsea",
            "ticker": "EPL-26OCT-1H-OVER1.5",
            "prop_type": "Period",
        }
        season_futures = {
            "title": "Denver Nuggets Total Season Wins",
            "ticker": "NBA-WINS-DEN",
            "prop_type": "Futures",
        }
        full_game = {
            "title": "Los Angeles Lakers vs Golden State Warriors",
            "ticker": "NBA-26OCT-LALGSW",
            "prop_type": "Game",
        }

        # Standard ladder filter: rejects period props AND season futures
        assert is_futures_or_period(period_prop) is True
        assert is_futures_or_period(season_futures) is True
        assert is_futures_or_period(full_game) is False

        # Speedrun ladder filter: ALLOWS period props! Only rejects futures
        assert is_futures_only(period_prop) is False, "Speedrun must permit fast period props"
        assert is_futures_only(season_futures) is True, "Speedrun must reject season futures"
        assert is_futures_only(full_game) is False

    def test_prop_duration_calculation(self):
        """Period props should have ~1.0 hour duration for fast 3-hour turnaround."""
        half_prop = {"ticker": "EPL-1H-GOALS", "title": "First Half Goals"}
        full_game = {"ticker": "NBA-LALGSW", "title": "Full Game"}

        assert get_prop_duration_hours(half_prop, "SOC") == 1.0
        assert get_prop_duration_hours(full_game, "NBA") == 2.5

    def test_speedrun_roadmap_generation(self):
        """Roadmap for Speedrun should have 10 steps with ~1.70 compounding multiplier."""
        roadmap = LadderPicker.generate_speedrun_roadmap(base_stake=10.0, current_bankroll=10.0, current_step=1)
        assert len(roadmap) == 10
        assert roadmap[0]["step_number"] == 1
        assert roadmap[0]["wager"] == 10.0
        assert roadmap[0]["ladder_type"] == "SPEEDRUN_3H"
        assert roadmap[0]["profit_pct"] >= 65.0
        assert roadmap[9]["step_number"] == 10
        assert roadmap[9]["projected_payout"] > 1500.0  # 10 * 1.70^10 ~ 2,015

    def test_find_earliest_speedrun_step_parlay(self):
        """Speedrun parlay assembler finds valid 1-leg or 2-leg combo within price limit."""
        now = datetime.now(ZoneInfo("America/New_York"))
        mock_candidates = [
            {
                "ticker": "TICK1",
                "game_key": "GAME1",
                "sport": "SOC",
                "team": "Team A",
                "price": 0.75,
                "confidence": 76.0,
                "start_dt": now + timedelta(minutes=30),
                "est_end_dt": now + timedelta(hours=1.5),
                "start_time_iso": (now + timedelta(minutes=30)).isoformat(),
            },
            {
                "ticker": "TICK2",
                "game_key": "GAME2",
                "sport": "NBA",
                "team": "Team B",
                "price": 0.78,
                "confidence": 78.0,
                "start_dt": now + timedelta(minutes=45),
                "est_end_dt": now + timedelta(hours=2.0),
                "start_time_iso": (now + timedelta(minutes=45)).isoformat(),
            },
        ]
        parlay = LadderPicker.find_earliest_speedrun_step_parlay(mock_candidates, target_wager=10.0)
        assert parlay is not None
        assert parlay["combined_price"] <= SPEEDRUN_MAX_COMBINED_PRICE
        assert parlay["is_speedrun"] is True
        assert len(parlay["legs"]) == 2
