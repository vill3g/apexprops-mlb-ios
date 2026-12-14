"""
Unit and Integration Test Suite for Sports Parlay Ladder Autonomous Execution & Settlement.
Milestone M2: Autonomous Execution, 100% Rollover & Loss Reset

Verifies:
1. Compounding Rollover Payout Math Fix (100% parlay compounding vs straight-bet sum).
2. Automated Fail-Safe Loss Reset (guaranteeing zero excess capital risk).
3. HTTP 403 Internal Programmatic Order Placement Fix (_require_user_id).
4. Autonomous Background Deployment Loop in run_ladder_cycle.
5. Step Execution Error Validation (combo_executed == True required before DB write).
"""

import os
import sqlite3
import pytest
from unittest.mock import patch, MagicMock
from fastapi import HTTPException, Request

from backend.sports_engine.ladder_manager import LadderManager, init_ladder_db
from backend.sports_engine.ladder_executor import LadderExecutor
from backend.routes.engine_sports import _require_user_id
from backend.database.trade_store import TradeStore


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    """Provides a fresh hermetic SQLite database for each test."""
    test_db = tmp_path / "test_sports_ladder.db"
    monkeypatch.setattr("backend.sports_engine.ladder_manager.DB_PATH", str(test_db))
    from backend.sports_engine import ladder_manager
    ladder_manager.DB_PATH = str(test_db)
    ladder_manager.init_ladder_db()
    return str(test_db)


# =====================================================================
# 1. COMPOUNDING ROLLOVER PAYOUT MATH TESTS
# =====================================================================

class TestCompoundingRolloverPayoutMath:
    """Verifies 100% compounding rollover payout calculation in check_and_settle_ladder."""

    def test_rollover_payout_uses_potential_payout_on_win(self, isolated_db):
        """
        Feature 7: When is_win is True, payout must use potential_payout ($17.79),
        NOT wager + total_pnl ($13.34 straight-bet sum).
        """
        user_id = 901
        wager = 10.0
        potential_payout = 17.79
        combined_odds = 0.562

        chal = LadderManager.get_or_create_active_challenge(user_id=user_id, starting_stake=wager, auto_rollover=False)
        chal_id = chal["challenge_id"]

        # Step 1 with potential_payout = 17.79
        LadderManager.save_step(
            challenge_id=chal_id,
            step_number=1,
            wager=wager,
            combined_odds=combined_odds,
            potential_payout=potential_payout,
            legs=[{"ticker": "LEG_A"}, {"ticker": "LEG_B"}],
            status="ACTIVE",
            executed_order_id="combo_win_901",
        )

        # Mock TradeStore returning paper trade legs where individual straight-bet PnL sum is only +$3.34
        # (which previously under-rolled to $13.34 instead of true parlay $17.79)
        mock_trades = [
            {"trade_id": "t1", "combo_id": "combo_win_901", "status": "SETTLED", "pnl": 1.67, "exit_reason": "WIN"},
            {"trade_id": "t2", "combo_id": "combo_win_901", "status": "SETTLED", "pnl": 1.67, "exit_reason": "WIN"},
        ]

        with patch.object(TradeStore, "get_recent_trades", return_value=mock_trades):
            settle_res = LadderExecutor.check_and_settle_ladder(user_id=user_id)

        assert settle_res is not None
        assert settle_res["result"] == "WIN"
        # Must equal potential_payout ($17.79), NOT $13.34 ($10 + $3.34)
        assert settle_res["payout"] == 17.79
        assert settle_res["payout"] > (wager + 3.34)

        # Verify challenge current_bankroll is updated to $17.79
        updated_chal = LadderManager.get_active_challenge(user_id)
        assert float(updated_chal["current_bankroll"]) == 17.79

    def test_rollover_payout_fallback_to_combined_odds_when_potential_missing(self, isolated_db):
        """
        Verifies fallback calculation: round(wager / max(0.01, combined_odds), 2)
        when potential_payout is 0.0 or None.
        """
        user_id = 902
        wager = 25.0
        combined_odds = 0.550
        expected_fallback = round(25.0 / 0.550, 2)  # 45.45

        chal = LadderManager.get_or_create_active_challenge(user_id=user_id, starting_stake=wager, auto_rollover=False)
        chal_id = chal["challenge_id"]

        # Step with potential_payout = 0.0
        LadderManager.save_step(
            challenge_id=chal_id,
            step_number=1,
            wager=wager,
            combined_odds=combined_odds,
            potential_payout=0.0,
            legs=[{"ticker": "LEG_X"}, {"ticker": "LEG_Y"}],
            status="ACTIVE",
            executed_order_id="combo_win_902",
        )

        mock_trades = [
            {"trade_id": "t3", "combo_id": "combo_win_902", "status": "CLOSED", "pnl": 5.0, "exit_reason": "WIN"},
            {"trade_id": "t4", "combo_id": "combo_win_902", "status": "CLOSED", "pnl": 5.0, "exit_reason": "WIN"},
        ]

        with patch.object(TradeStore, "get_recent_trades", return_value=mock_trades):
            settle_res = LadderExecutor.check_and_settle_ladder(user_id=user_id)

        assert settle_res is not None
        assert settle_res["result"] == "WIN"
        assert settle_res["payout"] == expected_fallback


# =====================================================================
# 2. AUTOMATED FAIL-SAFE LOSS RESET TESTS
# =====================================================================

class TestAutomatedFailSafeLossReset:
    """Verifies that leg losses automatically reset the challenge back to Step 1 with 0 capital leak."""

    def test_failsafe_reset_on_step_1_loss(self, isolated_db):
        """
        When Step 1 loses:
        1. Step status is updated to SETTLED_LOSS with actual_payout = 0.0.
        2. Challenge resets to Step 1: current_step = 1, current_bankroll = starting_stake, status = 'ACTIVE'.
        3. Fresh PENDING Step 1 record is created.
        4. Zero excess capital is risked.
        """
        user_id = 903
        starting_stake = 10.0
        chal = LadderManager.get_or_create_active_challenge(user_id=user_id, starting_stake=starting_stake, auto_rollover=True)
        chal_id = chal["challenge_id"]

        LadderManager.save_step(
            challenge_id=chal_id,
            step_number=1,
            wager=starting_stake,
            combined_odds=0.562,
            potential_payout=17.79,
            legs=[{"ticker": "LEG_A"}, {"ticker": "LEG_B"}],
            status="ACTIVE",
            executed_order_id="combo_loss_903",
        )

        # Mock trade with a loss
        mock_trades = [
            {"trade_id": "t1", "combo_id": "combo_loss_903", "status": "SETTLED", "pnl": -5.0, "exit_reason": "LOSS"},
            {"trade_id": "t2", "combo_id": "combo_loss_903", "status": "SETTLED", "pnl": 1.67, "exit_reason": "WIN"},
        ]

        with patch.object(TradeStore, "get_recent_trades", return_value=mock_trades):
            settle_res = LadderExecutor.check_and_settle_ladder(user_id=user_id)

        assert settle_res is not None
        assert settle_res["result"] == "LOSS"
        assert settle_res["payout"] == 0.0

        # Verify challenge is active at Step 1 with base bankroll
        active_chal = LadderManager.get_active_challenge(user_id=user_id)
        assert active_chal is not None
        assert active_chal["current_step"] == 1
        assert float(active_chal["current_bankroll"]) == starting_stake
        assert active_chal["status"] == "ACTIVE"

        # Verify fresh PENDING Step 1 record is created
        steps = LadderManager.get_ladder_steps(active_chal["challenge_id"])
        pending_step1 = next((s for s in steps if s["step_number"] == 1), None)
        assert pending_step1 is not None
        assert pending_step1["status"] == "PENDING"
        assert float(pending_step1["wager"]) == starting_stake

    def test_failsafe_reset_on_mid_ladder_loss(self, isolated_db):
        """
        When Step 4 loses (where bankroll compounded to e.g. $56.32):
        1. Losing step is marked SETTLED_LOSS with actual_payout = 0.0.
        2. Challenge resets back to Step 1 with base starting_stake ($10.00), NOT compounded $56.32.
        3. Zero excess capital risk beyond initial stake.
        """
        user_id = 904
        starting_stake = 10.0
        compounded_bankroll = 56.32
        chal = LadderManager.get_or_create_active_challenge(user_id=user_id, starting_stake=starting_stake, auto_rollover=True)
        chal_id = chal["challenge_id"]

        # Advance challenge to Step 4 with compounded bankroll
        with sqlite3.connect(isolated_db) as conn:
            conn.execute(
                "UPDATE sports_ladder_challenge SET current_step = 4, current_bankroll = ? WHERE challenge_id = ?",
                (compounded_bankroll, chal_id),
            )

        LadderManager.save_step(
            challenge_id=chal_id,
            step_number=4,
            wager=compounded_bankroll,
            combined_odds=0.562,
            potential_payout=100.21,
            legs=[{"ticker": "LEG_M"}, {"ticker": "LEG_N"}],
            status="ACTIVE",
            executed_order_id="combo_loss_904",
        )

        mock_trades = [
            {"trade_id": "t1", "combo_id": "combo_loss_904", "status": "CLOSED", "pnl": -28.16, "exit_reason": "LOSS"},
            {"trade_id": "t2", "combo_id": "combo_loss_904", "status": "CLOSED", "pnl": -28.16, "exit_reason": "LOSS"},
        ]

        with patch.object(TradeStore, "get_recent_trades", return_value=mock_trades):
            settle_res = LadderExecutor.check_and_settle_ladder(user_id=user_id)

        assert settle_res is not None
        assert settle_res["result"] == "LOSS"
        assert settle_res["payout"] == 0.0

        # Challenge must be reset to Step 1 and bankroll reset to starting_stake ($10.00)
        active_chal = LadderManager.get_active_challenge(user_id=user_id)
        assert active_chal["current_step"] == 1
        assert float(active_chal["current_bankroll"]) == starting_stake
        assert float(active_chal["current_bankroll"]) != compounded_bankroll
        assert active_chal["status"] == "ACTIVE"


# =====================================================================
# 3. HTTP 403 INTERNAL PROGRAMMATIC ORDER PLACEMENT FIX TESTS
# =====================================================================

class TestInternalProgrammaticOrderPlacement:
    """Verifies that internal calls bypass HTTP 403 check in _require_user_id."""

    def test_internal_call_uid7_bypasses_403(self):
        """
        When called programmatically from within backend (request is None and user_id=7):
        _require_user_id(7, None) must return 7 without raising HTTPException 403.
        """
        uid = _require_user_id(7, request=None)
        assert uid == 7

    def test_internal_call_other_users_bypasses_403(self):
        """Internal call with arbitrary user_id returns user_id directly."""
        uid = _require_user_id(42, request=None)
        assert uid == 42

    def test_external_unauthenticated_call_for_uid7_rejected(self):
        """
        When called with an external Request object without owner or auth credentials:
        Must still raise HTTP 403 to protect the account from spoofing.
        """
        mock_request = MagicMock(spec=Request)
        mock_request.session = {}
        mock_request.cookies = {}
        mock_request.headers = {}
        mock_request.query_params = {}
        mock_request.state = MagicMock()
        mock_request.state.is_owner = False
        mock_request.state.user = None

        with patch("backend.routes.engine_sports._authenticated_user_id", return_value=None), \
             patch("backend.routes.engine_sports.caller_has_owner_access", return_value=False), \
             patch("backend.routes.engine_sports._resolve_user_id", return_value=7):
            with pytest.raises(HTTPException) as exc_info:
                _require_user_id(7, request=mock_request)
            assert exc_info.value.status_code == 403


# =====================================================================
# 4. AUTONOMOUS BACKGROUND DEPLOYMENT LOOP TESTS
# =====================================================================

class TestAutonomousBackgroundDeploymentLoop:
    """Verifies run_ladder_cycle automatically deploys PENDING steps when auto_rollover is on."""

    def test_pending_step_auto_deployed_when_candidates_available(self, isolated_db):
        """
        When user has an active challenge with current_step in PENDING status,
        run_ladder_cycle() calls execute_step() and transitions it to ACTIVE.
        """
        user_id = 905
        chal = LadderManager.get_or_create_active_challenge(user_id=user_id, starting_stake=10.0, auto_rollover=True)
        chal_id = chal["challenge_id"]

        # Create PENDING Step 1
        LadderManager.save_step(
            challenge_id=chal_id,
            step_number=1,
            wager=10.0,
            combined_odds=0.562,
            potential_payout=17.79,
            legs=[],
            status="PENDING",
        )

        mock_user = {"id": user_id, "username": "test_trader"}
        mock_exec_res = {
            "status": "ok",
            "challenge_id": chal_id,
            "step_number": 1,
            "order_id": "combo_auto_dep_905",
            "wager": 10.0,
        }

        with patch("backend.sports_engine.ladder_executor.get_all_active_users", return_value=[mock_user]), \
             patch.object(LadderExecutor, "execute_step", return_value=mock_exec_res) as mock_exec:
            LadderExecutor.run_ladder_cycle()

            # Verify execute_step was automatically called
            mock_exec.assert_called_once_with(
                challenge_id=chal_id,
                step_number=1,
                user_id=user_id,
                explicit_legs=[],
            )

    def test_pending_step_not_deployed_if_auto_rollover_disabled(self, isolated_db):
        """When auto_rollover is False, run_ladder_cycle does NOT deploy PENDING steps automatically."""
        user_id = 906
        chal = LadderManager.get_or_create_active_challenge(user_id=user_id, starting_stake=10.0, auto_rollover=False)
        chal_id = chal["challenge_id"]

        LadderManager.save_step(
            challenge_id=chal_id,
            step_number=1,
            wager=10.0,
            combined_odds=0.562,
            potential_payout=17.79,
            legs=[],
            status="PENDING",
        )

        mock_user = {"id": user_id, "username": "manual_trader"}

        with patch("backend.sports_engine.ladder_executor.get_all_active_users", return_value=[mock_user]), \
             patch.object(LadderExecutor, "execute_step") as mock_exec:
            LadderExecutor.run_ladder_cycle()
            mock_exec.assert_not_called()

    def test_active_step_not_re_deployed(self, isolated_db):
        """When current step is already ACTIVE (in play), run_ladder_cycle does not re-deploy it."""
        user_id = 907
        chal = LadderManager.get_or_create_active_challenge(user_id=user_id, starting_stake=10.0, auto_rollover=True)
        chal_id = chal["challenge_id"]

        LadderManager.save_step(
            challenge_id=chal_id,
            step_number=1,
            wager=10.0,
            combined_odds=0.562,
            potential_payout=17.79,
            legs=[{"ticker": "LEG_1"}, {"ticker": "LEG_2"}],
            status="ACTIVE",
            executed_order_id="existing_order_907",
        )

        mock_user = {"id": user_id, "username": "active_trader"}

        with patch("backend.sports_engine.ladder_executor.get_all_active_users", return_value=[mock_user]), \
             patch.object(LadderExecutor, "execute_step") as mock_exec:
            LadderExecutor.run_ladder_cycle()
            mock_exec.assert_not_called()


# =====================================================================
# 5. STEP EXECUTION ERROR VALIDATION TESTS
# =====================================================================

class TestStepExecutionErrorValidation:
    """Verifies combo_executed == True validation in LadderExecutor.execute_step."""

    def test_execution_failure_does_not_record_active_order(self, isolated_db):
        """
        Feature 11: If api_sports_combo_execute returns combo_executed == False,
        execute_step must return failure status and NOT call LadderManager.record_step_execution.
        """
        user_id = 908
        chal = LadderManager.get_or_create_active_challenge(user_id=user_id, starting_stake=10.0)
        chal_id = chal["challenge_id"]

        mock_user_obj = {"id": user_id, "username": "trader908"}
        mock_legs = [
            {"ticker": "LEG_A", "team": "Team A", "side": "YES", "price": 0.75},
            {"ticker": "LEG_B", "team": "Team B", "side": "YES", "price": 0.75},
        ]

        # Order bridge returns failure
        failed_result = {
            "status": "error",
            "combo_executed": False,
            "message": "Kalshi 429 Rate Limit Exceeded",
        }

        with patch("backend.sports_engine.ladder_executor.get_user_by_id", return_value=mock_user_obj), \
             patch("backend.routes.engine_sports.api_sports_combo_execute", return_value=failed_result), \
             patch.object(LadderManager, "record_step_execution") as mock_record:

            res = LadderExecutor.execute_step(
                challenge_id=chal_id,
                step_number=1,
                user_id=user_id,
                explicit_legs=mock_legs,
            )

            assert res["status"] == "error"
            assert "Kalshi 429" in res["message"]
            # Crucial: DB must NOT record an active step with a dummy order ID
            mock_record.assert_not_called()

            steps = LadderManager.get_ladder_steps(chal_id)
            active_steps = [s for s in steps if s["status"] == "ACTIVE"]
            assert len(active_steps) == 0

    def test_execution_success_records_active_order(self, isolated_db):
        """
        When combo_executed is True, step is recorded as ACTIVE with genuine combo_id.
        """
        user_id = 909
        chal = LadderManager.get_or_create_active_challenge(user_id=user_id, starting_stake=10.0)
        chal_id = chal["challenge_id"]

        mock_user_obj = {"id": user_id, "username": "trader909"}
        mock_legs = [
            {"ticker": "LEG_C", "team": "Team C", "side": "YES", "price": 0.75},
            {"ticker": "LEG_D", "team": "Team D", "side": "YES", "price": 0.75},
        ]

        success_result = {
            "status": "ok",
            "combo_executed": True,
            "combo_id": "real_kalshi_combo_order_999",
            "trade_size": 10.0,
        }

        with patch("backend.sports_engine.ladder_executor.get_user_by_id", return_value=mock_user_obj), \
             patch("backend.routes.engine_sports.api_sports_combo_execute", return_value=success_result):

            res = LadderExecutor.execute_step(
                challenge_id=chal_id,
                step_number=1,
                user_id=user_id,
                explicit_legs=mock_legs,
            )

            assert res["status"] == "ok"
            assert res["order_id"] == "real_kalshi_combo_order_999"

            # Check DB has recorded ACTIVE step with the real combo ID
            steps = LadderManager.get_ladder_steps(chal_id)
            active_step = next((s for s in steps if s["step_number"] == 1 and s["status"] == "ACTIVE"), None)
            assert active_step is not None
            assert active_step["executed_order_id"] == "real_kalshi_combo_order_999"


# =====================================================================
# 6. INTEGRATED FULL SETTLEMENT & ROLLOVER LIFECYCLE
# =====================================================================

class TestIntegratedSettlementAndRolloverLifecycle:
    """Verifies Step 1 win -> Step 2 auto-advance with 100% compounded bankroll."""

    def test_settle_win_advances_and_deploys_step_2_autonomously(self, isolated_db):
        """
        1. Step 1 settles as WIN with 100% rollover payout ($17.79).
        2. auto_rollover triggers execute_step() for Step 2.
        3. Challenge advances to Step 2 with bankroll = $17.79.
        """
        user_id = 910
        starting_stake = 10.0
        chal = LadderManager.get_or_create_active_challenge(user_id=user_id, starting_stake=starting_stake, auto_rollover=True)
        chal_id = chal["challenge_id"]

        LadderManager.save_step(
            challenge_id=chal_id,
            step_number=1,
            wager=starting_stake,
            combined_odds=0.562,
            potential_payout=17.79,
            legs=[{"ticker": "LEG_1"}, {"ticker": "LEG_2"}],
            status="ACTIVE",
            executed_order_id="step1_order_910",
        )

        mock_trades = [
            {"trade_id": "t1", "combo_id": "step1_order_910", "status": "SETTLED", "pnl": 3.89, "exit_reason": "WIN"},
            {"trade_id": "t2", "combo_id": "step1_order_910", "status": "SETTLED", "pnl": 3.90, "exit_reason": "WIN"},
        ]

        with patch.object(TradeStore, "get_recent_trades", return_value=mock_trades), \
             patch.object(LadderExecutor, "execute_step") as mock_exec_step2:

            settle_res = LadderExecutor.check_and_settle_ladder(user_id=user_id)

            assert settle_res["result"] == "WIN"
            assert settle_res["payout"] == 17.79
            assert settle_res["next_step"] == 2

            # Verify execute_step was called for Step 2
            mock_exec_step2.assert_called_once_with(
                challenge_id=chal_id,
                step_number=2,
                user_id=user_id,
            )

        # Challenge bankroll is now 100% of Step 1 payout ($17.79)
        updated_chal = LadderManager.get_active_challenge(user_id)
        assert float(updated_chal["current_bankroll"]) == 17.79
        assert updated_chal["current_step"] == 2
