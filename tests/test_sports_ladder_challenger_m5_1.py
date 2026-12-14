"""
Adversarial Stress Test Suite - Milestone M5 Feature 18
Challenger 1: Mathematical Compounding & Execution Resilience

Empirically challenges:
1. Compounding math precision across extreme boundary stakes:
   - Minimum ($1.00), maximum ($10,000.00), fractional ($13.37, $2.49, $99.99).
   - Cumulative 10-step iterative drift vs closed-form P = S * 1.78^10.
   - Nominal roadmap compounding and live parlay super-compounding.
2. Automated fail-safe loss reset resilience:
   - Consecutive losses at Step 1 with zero capital leakage.
   - Mid-ladder losses at Steps 4, 7, and 9 resetting to Step 1 ($starting_stake).
   - Autonomous resumption of Step 1 via run_ladder_cycle().
3. Database concurrency & transaction integrity:
   - Rapid concurrent settlement ticks & idempotence / race conditions.
   - SQLite WAL mode high-throughput concurrency & locking guards.
   - Transaction rollback integrity under injected failure.
4. Error handling & edge case resilience:
   - Corrupt legs_json in SQLite gracefully handled without JSONDecodeError.
   - Custom stake overwrite vulnerability in get_or_create_active_challenge.
   - Zero-division vulnerability in LadderPicker.assemble_step_parlay.
   - Candidate dictionary missing-key vulnerability (KeyError vs get()).
   - Sub-penny float precision handling in SQLite.
   - Malformed trade items in TradeStore.
   - Degenerate stake inputs gracefully defaulted.
"""

import os
import re
import math
import json
import sqlite3
import concurrent.futures
from typing import Dict, Any, List, Optional
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from unittest.mock import patch, MagicMock

import pytest

from backend.sports_engine.ladder_picker import (
    LadderPicker,
    TARGET_MIN_PROFIT_PCT,
    MAX_COMBINED_PRICE,
)
from backend.sports_engine.ladder_manager import LadderManager, init_ladder_db
from backend.sports_engine.ladder_executor import LadderExecutor


@pytest.fixture
def isolated_challenger_db(tmp_path, monkeypatch):
    """Provides a completely isolated SQLite database for challenger testing."""
    test_db = tmp_path / "test_sports_ladder_challenger_m5_1.db"
    monkeypatch.setattr("backend.sports_engine.ladder_manager.DB_PATH", str(test_db))
    from backend.sports_engine import ladder_manager
    ladder_manager.DB_PATH = str(test_db)
    ladder_manager.init_ladder_db()
    return str(test_db)


# =====================================================================
# AREA 1: COMPOUNDING MATH PRECISION ACROSS EXTREME BOUNDARY STAKES
# =====================================================================

class TestAdversarialCompoundingMathPrecision:
    """Stress-tests mathematical compounding precision across boundary and fractional stakes."""

    @pytest.mark.parametrize("stake", [1.00, 10.00, 13.37, 25.00, 99.99, 500.00, 10000.00])
    def test_compounding_target_formula_precision_boundary_stakes(self, isolated_challenger_db, stake):
        """
        Verifies target_payout calculation P = S * 1.78^10 matches closed-form math
        across minimum ($1.00), maximum ($10,000.00), and fractional ($13.37) stakes.
        """
        expected_target = round(stake * (1.78 ** 10), 2)
        chal = LadderManager.reset_challenge(user_id=101, starting_stake=stake)

        assert chal["starting_stake"] == stake
        assert chal["target_payout"] == expected_target

        # Verify DB persisted value matches
        with sqlite3.connect(isolated_challenger_db) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT starting_stake, target_payout FROM sports_ladder_challenge WHERE challenge_id = ?",
                (chal["challenge_id"],)
            ).fetchone()
            assert float(row["starting_stake"]) == stake
            assert float(row["target_payout"]) == expected_target

    @pytest.mark.parametrize("stake", [1.00, 10.00, 13.37, 25.00, 10000.00])
    def test_10_step_iterative_drift_vs_target_payout(self, stake):
        """
        Empirically verifies that sequential step-by-step intermediate penny-rounding
        compounding does not deviate significantly from the closed-form target S * 1.78^10.
        Cumulative drift over 10 consecutive steps must remain strictly under 0.05%.
        """
        target_payout = round(stake * (1.78 ** 10), 2)

        running_bankroll = float(stake)
        for step in range(1, 11):
            wager = round(running_bankroll, 2)
            step_payout = round(wager * 1.78, 2)
            running_bankroll = step_payout

        final_bankroll = running_bankroll
        absolute_drift = abs(final_bankroll - target_payout)
        relative_drift_pct = (absolute_drift / target_payout) * 100.0

        # Max allowed relative drift is < 0.05% across all stakes
        assert relative_drift_pct < 0.05, (
            f"Stake ${stake}: final bankroll ${final_bankroll:.2f} drifted by {relative_drift_pct:.4f}% "
            f"from target ${target_payout:.2f} (drift = ${absolute_drift:.2f})"
        )

    def test_roadmap_nominal_compounding_math(self):
        """
        Verifies LadderPicker.generate_full_10_step_roadmap nominal compounding
        projection matches S * 1.78^10 within 0.05% when slates are projected.
        """
        for stake in (1.00, 13.37, 10000.00):
            with patch("backend.sports_engine.ladder_picker.LadderPicker.extract_high_probability_candidates", return_value=[]):
                roadmap = LadderPicker.generate_full_10_step_roadmap(
                    base_stake=stake, current_bankroll=stake, current_step=1
                )
                assert len(roadmap) == 10
                assert roadmap[0]["wager"] == stake
                assert roadmap[0]["step_number"] == 1

                for i in range(len(roadmap)):
                    step = roadmap[i]
                    assert step["wager"] > 0
                    assert step["projected_payout"] > step["wager"]
                    assert step["projected_profit"] > 0
                    assert not math.isnan(step["wager"])
                    assert not math.isinf(step["wager"])

                    if i > 0:
                        assert step["wager"] >= roadmap[i - 1]["wager"]

                step_10_target = round(stake * (1.78 ** 10), 2)
                relative_drift = abs(roadmap[-1]["projected_payout"] - step_10_target) / step_10_target
                assert relative_drift < 0.05, f"Nominal roadmap drifted by {relative_drift:.4f}"

    def test_subpenny_fractional_stake_storage_behavior(self, isolated_challenger_db):
        """
        CHALLENGE: Sub-penny stakes (e.g. $13.3789) passed to LadderManager.reset_challenge.
        Exposes whether sports_ladder_challenge.starting_stake preserves unrounded floats
        while sports_ladder_steps.wager rounds to 2 decimal places.
        """
        chal = LadderManager.reset_challenge(user_id=102, starting_stake=13.3789)
        # Empirical check: is starting_stake unrounded float 13.3789?
        raw_stake = chal["starting_stake"]
        steps = LadderManager.get_ladder_steps(chal["challenge_id"])
        step1_wager = steps[0]["wager"]

        # If starting_stake was not rounded to 2 decimal places, raw_stake != 13.38
        is_rounded = (raw_stake == 13.38)
        assert is_rounded, (
            f"VULNERABILITY DETECTED: LadderManager.reset_challenge does not round starting_stake to cents! "
            f"Challenge starting_stake={raw_stake} vs step wager={step1_wager}"
        )


# =====================================================================
# AREA 2: AUTOMATED FAIL-SAFE LOSS RESET RESILIENCE & ZERO CAPITAL LEAKAGE
# =====================================================================

class TestAdversarialFailSafeLossReset:
    """Stress-tests fail-safe loss reset behavior across consecutive and mid-ladder losses."""

    def test_consecutive_losses_at_step_1_zero_capital_leak(self, isolated_challenger_db):
        """
        Verifies 10 consecutive losses at Step 1:
        - Challenge remains ACTIVE at Step 1.
        - current_bankroll strictly resets to starting_stake ($10.00).
        - Step 1 is immediately re-armed to PENDING.
        - Zero cumulative phantom debt or negative bankroll accumulation.
        """
        starting_stake = 10.0
        chal = LadderManager.get_or_create_active_challenge(user_id=201, starting_stake=starting_stake)
        chal_id = chal["challenge_id"]

        for iteration in range(10):
            # Step 1 goes ACTIVE
            LadderManager.save_step(
                challenge_id=chal_id,
                step_number=1,
                wager=starting_stake,
                combined_odds=0.562,
                potential_payout=17.79,
                legs=[{"ticker": f"LEG_ITER_{iteration}"}],
                status="ACTIVE",
                executed_order_id=f"order_iter_{iteration}",
            )

            # Step 1 settles as LOSS
            settle_res = LadderManager.record_step_settlement(
                challenge_id=chal_id,
                step_number=1,
                is_win=False,
                actual_payout=0.0,
            )

            assert settle_res["result"] == "LOSS"
            assert settle_res["current_step"] == 1
            assert settle_res["current_bankroll"] == starting_stake

            # Simulate LadderExecutor re-arming Step 1 to PENDING (as done in check_and_settle_ladder)
            LadderManager.save_step(
                challenge_id=chal_id,
                step_number=1,
                wager=starting_stake,
                combined_odds=0.562,
                potential_payout=round(starting_stake * 1.78, 2),
                legs=[],
                status="PENDING",
            )

            # Query DB directly to verify persistence
            chal_state = LadderManager.get_active_challenge(user_id=201)
            assert chal_state["status"] == "ACTIVE"
            assert chal_state["current_step"] == 1
            assert float(chal_state["current_bankroll"]) == starting_stake

            steps = LadderManager.get_ladder_steps(chal_id)
            step1 = next(s for s in steps if s["step_number"] == 1)
            assert step1["status"] == "PENDING"
            assert float(step1["wager"]) == starting_stake

    @pytest.mark.parametrize("loss_step,expected_wager_approx", [
        (4, 56.39),
        (7, 318.01),
        (9, 1007.59),
    ])
    def test_mid_ladder_losses_fail_safe_reset(self, isolated_challenger_db, loss_step, expected_wager_approx):
        """
        Stress-tests mid-ladder losses at Steps 4, 7, and 9:
        - Compound bankroll up to loss_step.
        - Settle loss_step as LOSS.
        - Verify:
          1. loss_step is recorded as SETTLED_LOSS with actual_payout = 0.0.
          2. Challenge resets to Step 1 with current_bankroll = starting_stake ($10.00, NOT 0.0 or accumulated bankroll).
          3. Step 1 is re-armed as PENDING with wager = starting_stake.
          4. Zero excess capital leakage: user balance is only exposed to starting_stake.
        """
        starting_stake = 10.0
        uid = 2000 + loss_step
        chal = LadderManager.reset_challenge(user_id=uid, starting_stake=starting_stake)
        chal_id = chal["challenge_id"]

        running_bankroll = starting_stake

        # Win up to (loss_step - 1)
        for s in range(1, loss_step):
            wager = running_bankroll
            payout = round(wager * 1.78, 2)
            LadderManager.record_step_execution(
                challenge_id=chal_id,
                step_number=s,
                order_id=f"order_{uid}_step_{s}",
                wager=wager,
                combined_odds=0.562,
                legs=[{"ticker": f"LEG_{s}"}],
            )
            LadderManager.record_step_settlement(
                challenge_id=chal_id,
                step_number=s,
                is_win=True,
                actual_payout=payout,
            )
            running_bankroll = payout

        # Execute loss_step
        loss_wager = running_bankroll
        assert abs(loss_wager - expected_wager_approx) < 5.0, (
            f"Step {loss_step} expected ~${expected_wager_approx}, got ${loss_wager}"
        )

        LadderManager.record_step_execution(
            challenge_id=chal_id,
            step_number=loss_step,
            order_id=f"order_{uid}_step_{loss_step}",
            wager=loss_wager,
            combined_odds=0.562,
            legs=[{"ticker": f"LEG_{loss_step}"}],
        )

        # Settle as LOSS
        settle_res = LadderManager.record_step_settlement(
            challenge_id=chal_id,
            step_number=loss_step,
            is_win=False,
            actual_payout=0.0,
        )

        assert settle_res["result"] == "LOSS"
        assert settle_res["current_step"] == 1
        assert settle_res["current_bankroll"] == starting_stake

        # Verify challenge DB state
        chal_after = LadderManager.get_active_challenge(user_id=uid)
        assert chal_after["current_step"] == 1
        assert chal_after["current_bankroll"] == starting_stake
        assert chal_after["status"] == "ACTIVE"

        # Verify Step 1 is re-armed as PENDING
        steps_after = LadderManager.get_ladder_steps(chal_id)
        step1_after = next(s for s in steps_after if s["step_number"] == 1)
        assert step1_after["status"] == "PENDING"
        assert step1_after["wager"] == starting_stake

        # Verify loss_step is recorded as SETTLED_LOSS
        loss_step_rec = next(s for s in steps_after if s["step_number"] == loss_step)
        assert loss_step_rec["status"] == "SETTLED_LOSS"
        assert loss_step_rec["actual_payout"] == 0.0

    def test_autonomous_resumption_of_step_1_via_run_ladder_cycle(self, isolated_challenger_db):
        """
        Verifies that after a mid-ladder loss, LadderExecutor.run_ladder_cycle()
        detects the PENDING Step 1 record and autonomously executes it when
        valid full contract candidates are available.
        """
        uid = 250
        chal = LadderManager.reset_challenge(user_id=uid, starting_stake=10.0)
        chal_id = chal["challenge_id"]

        # Simulate mid-ladder loss at Step 4
        LadderManager.save_step(
            challenge_id=chal_id,
            step_number=4,
            wager=56.39,
            combined_odds=0.562,
            potential_payout=100.37,
            legs=[{"ticker": "LEG_4"}],
            status="ACTIVE",
            executed_order_id="order_4",
        )
        LadderManager.record_step_settlement(chal_id, 4, is_win=False, actual_payout=0.0)

        # Step 1 is now PENDING
        steps = LadderManager.get_ladder_steps(chal_id)
        step1 = next(s for s in steps if s["step_number"] == 1)
        assert step1["status"] == "PENDING"

        now = datetime.now(ZoneInfo("America/New_York"))
        # Full contract compliant candidates with all fields
        mock_candidates = [
            {
                "ticker": "CAND_1",
                "event_ticker": "KXSOCCER-26OCT26TEAM1",
                "team": "Team A",
                "side": "YES",
                "price": 0.75,
                "confidence": 80.0,
                "start_dt": now,
                "start_time_iso": now.isoformat(),
                "game_key": "26OCT26TEAM1A",
                "sport": "SOC",
                "prop_type": "Floor Totals",
                "priority_tier": 1,
                "line": "Over 0.5",
                "matchup": "Team A vs Opp",
            },
            {
                "ticker": "CAND_2",
                "event_ticker": "KXSOCCER-26OCT26TEAM2",
                "team": "Team B",
                "side": "YES",
                "price": 0.75,
                "confidence": 80.0,
                "start_dt": now,
                "start_time_iso": now.isoformat(),
                "game_key": "26OCT26TEAM2B",
                "sport": "SOC",
                "prop_type": "Floor Totals",
                "priority_tier": 1,
                "line": "Over 0.5",
                "matchup": "Team B vs Opp",
            },
        ]

        with patch("backend.sports_engine.ladder_executor.get_all_active_users", return_value=[{"id": uid}]), \
             patch("backend.sports_engine.ladder_executor.get_user_by_id", return_value={"id": uid}), \
             patch("backend.sports_engine.ladder_picker.LadderPicker.extract_high_probability_candidates", return_value=mock_candidates), \
             patch("backend.sports_engine.ladder_picker.LadderPicker.partition_into_chronological_windows", return_value=[mock_candidates]), \
             patch("backend.routes.engine_sports.api_sports_combo_execute", return_value={"combo_executed": True, "combo_id": "auto_resumed_order_1"}):

            LadderExecutor.run_ladder_cycle()

        # Step 1 must have been autonomously executed!
        steps_post = LadderManager.get_ladder_steps(chal_id)
        step1_post = next(s for s in steps_post if s["step_number"] == 1)
        assert step1_post["status"] == "ACTIVE"
        assert step1_post["executed_order_id"] == "auto_resumed_order_1"
        assert step1_post["wager"] == 10.0


# =====================================================================
# AREA 3: DATABASE CONCURRENCY & TRANSACTION INTEGRITY
# =====================================================================

class TestAdversarialDatabaseConcurrency:
    """Stress-tests database concurrency, locking guards, and transaction rollbacks."""

    def test_concurrent_settlement_ticks_race_condition(self, isolated_challenger_db):
        """
        CHALLENGE: Simulates 10 concurrent threads simultaneously attempting to settle
        the active step via LadderExecutor.check_and_settle_ladder(user_id).
        Exposes whether record_step_settlement lacks an optimistic concurrency guard
        (WHERE step_id = ? AND status = 'ACTIVE'), causing multiple duplicate winning
        settlements and multiple auto-rollover order submissions.
        """
        uid = 301
        chal = LadderManager.reset_challenge(user_id=uid, starting_stake=10.0)
        chal_id = chal["challenge_id"]

        order_id = "concurrent_order_test_1"
        LadderManager.record_step_execution(
            challenge_id=chal_id,
            step_number=1,
            order_id=order_id,
            wager=10.0,
            combined_odds=0.562,
            legs=[{"ticker": "LEG_1"}, {"ticker": "LEG_2"}],
        )

        mock_trades = [
            {"combo_id": order_id, "status": "SETTLED", "pnl": 3.89, "exit_reason": "WIN"},
            {"combo_id": order_id, "status": "SETTLED", "pnl": 3.90, "exit_reason": "WIN"},
        ]

        results = []
        with patch("backend.sports_engine.ladder_executor.TradeStore.get_recent_trades", return_value=mock_trades):
            with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
                futures = [executor.submit(LadderExecutor.check_and_settle_ladder, uid) for _ in range(10)]
                for f in concurrent.futures.as_completed(futures):
                    results.append(f.result())

        successful_settlements = [r for r in results if r is not None and r.get("status") == "ok"]

        # Under robust atomic locking, exactly 1 settlement should succeed.
        # If > 1 succeed, it proves the race condition exists.
        assert len(successful_settlements) == 1, (
            f"CONCURRENCY RACE CONDITION DETECTED: {len(successful_settlements)} duplicate settlements occurred concurrently! "
            f"record_step_settlement lacks an optimistic locking check 'WHERE step_id = ? AND status = ACTIVE'."
        )

    def test_concurrent_database_operations_wal_lock_immunity(self, isolated_challenger_db):
        """
        Runs 50 concurrent mixed database operations (reads, step saves, resets, settlements)
        across 10 threads to verify that WAL mode prevents sqlite3.OperationalError: database is locked.
        """
        errors = []

        def worker_op(idx: int):
            try:
                uid = 350 + (idx % 5)
                chal = LadderManager.get_or_create_active_challenge(user_id=uid, starting_stake=10.0)
                chal_id = chal["challenge_id"]

                # Perform read
                LadderManager.get_ladder_steps(chal_id)

                # Perform write
                LadderManager.save_step(
                    challenge_id=chal_id,
                    step_number=1,
                    wager=10.0,
                    combined_odds=0.562,
                    potential_payout=17.79,
                    legs=[{"ticker": f"LEG_WORKER_{idx}"}],
                    status="ACTIVE",
                    executed_order_id=f"order_worker_{idx}",
                )

                # Perform settlement
                LadderManager.record_step_settlement(
                    challenge_id=chal_id,
                    step_number=1,
                    is_win=(idx % 2 == 0),
                    actual_payout=17.79 if (idx % 2 == 0) else 0.0,
                )
            except Exception as e:
                errors.append(e)

        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
            futures = [executor.submit(worker_op, i) for i in range(50)]
            concurrent.futures.wait(futures)

        assert len(errors) == 0, f"Encountered database concurrency errors: {errors}"

    def test_transaction_rollback_on_failure(self, isolated_challenger_db):
        """
        Verifies that when a SQLite transaction fails, the transaction is rolled back
        cleanly without leaving partial corrupt states.
        """
        from backend.sports_engine.ladder_manager import _get_connection

        # In SQLite, executing invalid SQL inside with conn: triggers rollback
        with pytest.raises(sqlite3.OperationalError):
            with _get_connection() as conn:
                conn.execute(
                    "INSERT INTO sports_ladder_challenge (challenge_id, user_id, status, created_at, updated_at) "
                    "VALUES ('fail_chal_1', 999, 'ACTIVE', 'now', 'now')"
                )
                # Intentionally trigger an error
                conn.execute("INSERT INTO non_existent_table VALUES (1, 2, 3)")

        # Verify fail_chal_1 was NOT committed
        with _get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM sports_ladder_challenge WHERE challenge_id = 'fail_chal_1'")
            row = cursor.fetchone()
            assert row is None, "Failed transaction was not rolled back!"


# =====================================================================
# AREA 4: ERROR HANDLING & RESILIENCE
# =====================================================================

class TestAdversarialErrorHandlingAndResilience:
    """Stress-tests corruption handling, zero-division guards, and degenerate inputs."""

    def test_corrupt_legs_json_in_sqlite(self, isolated_challenger_db):
        """
        Verifies that corrupt legs_json in SQLite (e.g. invalid JSON string)
        is caught gracefully by LadderManager.get_ladder_steps without throwing JSONDecodeError.
        """
        chal = LadderManager.reset_challenge(user_id=401, starting_stake=10.0)
        chal_id = chal["challenge_id"]

        # Directly insert corrupt JSON into SQLite
        with sqlite3.connect(isolated_challenger_db) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO sports_ladder_steps
                (step_id, challenge_id, step_number, status, wager, combined_odds, potential_payout, actual_payout, legs_json, created_at)
                VALUES ('corrupt_step_1', ?, 1, 'PENDING', 10.0, 0.562, 17.79, 0.0, '{"corrupted: true, invalid json', 'now')
                """,
                (chal_id,)
            )
            conn.commit()

        # Should not raise json.JSONDecodeError; legs should fallback to []
        steps = LadderManager.get_ladder_steps(chal_id)
        assert len(steps) >= 1
        assert steps[0]["legs"] == []

    def test_custom_stake_retention_in_get_or_create_active_challenge(self, isolated_challenger_db):
        """
        CHALLENGE: A user configures custom starting stake ($25.00).
        Later, an internal caller or worker calls get_or_create_active_challenge(user_id)
        without passing starting_stake.
        Exposes whether default starting_stake=10.0 in get_or_create_active_challenge
        accidentally overwrites and downgrades the user's custom stake back to $10.00!
        """
        uid = 402
        # User sets custom stake to $25.00
        initial_chal = LadderManager.reset_challenge(user_id=uid, starting_stake=25.0)
        assert initial_chal["starting_stake"] == 25.0

        # Background worker or dashboard caller invokes get_or_create_active_challenge
        retrieved_chal = LadderManager.get_or_create_active_challenge(user_id=uid)

        # Must retain $25.00!
        assert retrieved_chal["starting_stake"] == 25.0, (
            f"STATE MUTATION BUG DETECTED: get_or_create_active_challenge(user_id={uid}) "
            f"overwrote custom starting_stake from 25.0 to {retrieved_chal['starting_stake']} "
            f"because default starting_stake=10.0 triggered line 180 stake update!"
        )

    def test_zero_division_guard_in_record_step_execution(self, isolated_challenger_db):
        """
        Verifies that record_step_execution guards against ZeroDivisionError
        when combined_odds is 0.0 or negative.
        """
        chal = LadderManager.reset_challenge(user_id=403, starting_stake=10.0)
        chal_id = chal["challenge_id"]

        # combined_odds = 0.0
        LadderManager.record_step_execution(
            challenge_id=chal_id,
            step_number=1,
            order_id="zero_odds_order",
            wager=10.0,
            combined_odds=0.0,
            legs=[],
        )

        steps = LadderManager.get_ladder_steps(chal_id)
        assert steps[0]["potential_payout"] > 0  # Guarded by max(0.01, combined_odds)

        # combined_odds = -0.05
        LadderManager.record_step_execution(
            challenge_id=chal_id,
            step_number=1,
            order_id="negative_odds_order",
            wager=10.0,
            combined_odds=-0.05,
            legs=[],
        )
        steps_neg = LadderManager.get_ladder_steps(chal_id)
        assert steps_neg[0]["potential_payout"] > 0

    def test_zero_division_guard_in_check_and_settle(self, isolated_challenger_db):
        """
        Verifies that check_and_settle_ladder does not raise ZeroDivisionError
        when combined_odds is 0.0 and potential_payout is 0.0 on a winning settlement.
        """
        uid = 404
        chal = LadderManager.reset_challenge(user_id=uid, starting_stake=10.0)
        chal_id = chal["challenge_id"]

        order_id = "zero_div_settle_order"
        with sqlite3.connect(isolated_challenger_db) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO sports_ladder_steps
                (step_id, challenge_id, step_number, status, wager, combined_odds, potential_payout, actual_payout, legs_json, executed_order_id, created_at)
                VALUES ('zero_div_step', ?, 1, 'ACTIVE', 10.0, 0.0, 0.0, 0.0, '[]', ?, 'now')
                """,
                (chal_id, order_id)
            )
            conn.commit()

        mock_trades = [{"combo_id": order_id, "status": "SETTLED", "pnl": 5.0, "exit_reason": "WIN"}]
        with patch("backend.sports_engine.ladder_executor.TradeStore.get_recent_trades", return_value=mock_trades):
            res = LadderExecutor.check_and_settle_ladder(uid)
            assert res is not None
            assert res["status"] == "ok"
            assert res["payout"] > 0  # Handled safely via max(0.01, combined_odds)

    def test_zero_division_guard_in_assemble_parlay(self):
        """
        CHALLENGE: Candidate legs with price = 0.0 passed to LadderPicker.assemble_step_parlay.
        Exposes whether line 526 round(((1.0 - final_price) / final_price) * 100.0, 1)
        crashes with ZeroDivisionError: float division by zero.
        """
        now = datetime.now(ZoneInfo("America/New_York"))
        degenerate_candidates = [
            {"ticker": "DEG_1", "team": "Team A", "price": 0.0, "confidence": 80.0, "start_dt": now, "sport": "SOC", "game_key": "GK1"},
            {"ticker": "DEG_2", "team": "Team B", "price": 0.0, "confidence": 80.0, "start_dt": now, "sport": "SOC", "game_key": "GK2"},
        ]

        # Should safely return None rather than raising unhandled ZeroDivisionError
        try:
            parlay = LadderPicker.assemble_step_parlay(degenerate_candidates, target_wager=10.0)
            assert parlay is None
        except ZeroDivisionError:
            pytest.fail("ZERO DIVISION BUG DETECTED: LadderPicker.assemble_step_parlay crashed with ZeroDivisionError on price=0.0!")

    def test_candidate_missing_keys_keyerror_vulnerability(self):
        """
        CHALLENGE: Candidate dictionary missing optional keys (e.g. event_ticker, matchup, line).
        Exposes whether assemble_step_parlay crashes with KeyError at line 537 l['event_ticker']
        instead of using .get() fallbacks.
        """
        now = datetime.now(ZoneInfo("America/New_York"))
        minimal_candidates = [
            {"ticker": "MIN_1", "team": "Team A", "side": "YES", "price": 0.75, "confidence": 80.0, "start_dt": now, "game_key": "GK1", "sport": "SOC", "prop_type": "Floor Totals"},
            {"ticker": "MIN_2", "team": "Team B", "side": "YES", "price": 0.75, "confidence": 80.0, "start_dt": now, "game_key": "GK2", "sport": "SOC", "prop_type": "Floor Totals"},
        ]

        try:
            parlay = LadderPicker.assemble_step_parlay(minimal_candidates, target_wager=10.0)
            assert parlay is not None
        except KeyError as e:
            pytest.fail(f"KEYERROR BUG DETECTED: LadderPicker.assemble_step_parlay crashed on missing key: {e}!")

    def test_malformed_trades_in_trade_store(self, isolated_challenger_db):
        """
        Verifies check_and_settle_ladder safely handles malformed trade items:
        - pnl is None or invalid string
        - status is missing or None
        - raw_json is None
        - exit_reason is None
        """
        uid = 405
        chal = LadderManager.reset_challenge(user_id=uid, starting_stake=10.0)
        chal_id = chal["challenge_id"]

        order_id = "malformed_trade_order"
        LadderManager.record_step_execution(
            challenge_id=chal_id,
            step_number=1,
            order_id=order_id,
            wager=10.0,
            combined_odds=0.562,
            legs=[{"ticker": "LEG_MALFORMED"}],
        )

        malformed_trades = [
            {"combo_id": order_id, "status": None, "pnl": None, "exit_reason": None, "raw_json": None},
            {"combo_id": order_id, "status": "SETTLED", "pnl": "invalid_number", "exit_reason": None},
        ]

        with patch("backend.sports_engine.ladder_executor.TradeStore.get_recent_trades", return_value=malformed_trades):
            # Must handle gracefully without crashing the daemon loop
            try:
                LadderExecutor.check_and_settle_ladder(uid)
            except Exception as e:
                pytest.fail(f"check_and_settle_ladder crashed on malformed trades: {e}")

    def test_degenerate_stake_inputs_in_manager(self, isolated_challenger_db):
        """
        Verifies that LadderManager.reset_challenge safely defaults to $10.00
        when passed degenerate stakes (0.0, negative, None).
        """
        for bad_stake in (0.0, -10.0, -500.0, None):
            chal = LadderManager.reset_challenge(user_id=406, starting_stake=bad_stake)
            assert chal["starting_stake"] == 10.0
            assert chal["current_bankroll"] == 10.0
            assert chal["target_payout"] == round(10.0 * (1.78 ** 10), 2)
