"""
Unit and Integration Test Suite for Sports Parlay Ladder Starting Bankroll Customization & Persistence.
Milestone M3: Features 12 & 13

Verifies:
1. Preset starting stakes ($5, $10, $25, $50) and custom stakes ($15.50, $100.00).
2. Target payout compounding formula P = S * 1.78^10 persistence and accuracy:
   - $5 -> $1,596.59 ($1,596.50 exact float)
   - $10 -> $3,193.18 ($3,193.01 exact float)
   - $25 -> $7,982.95 ($7,982.52 exact float)
   - $50 -> $15,965.90 ($15,965.04 exact float)
3. Input validation errors on /start and /reset (bounds $1.00 - $10,000.00, negative, zero, non-numeric).
4. Starting Stake Masking Bug fix:
   - Previous challenges are marked 'ARCHIVED' (not 'PAUSED').
   - get_active_challenge() queries only ('ACTIVE', 'WON_STEP').
   - Old active challenge never masks the new challenge.
   - Step 1 wager matches custom starting stake.
5. JSON body payload support on /start and /reset (e.g. {"starting_stake": 50, "auto_rollover": true}).
6. Direct LadderManager unit methods: save_challenge, reset_challenge, get_or_create_active_challenge.
"""

import os
import math
import json
import sqlite3
import pytest
from typing import Dict, Any, List, Optional
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend.sports_engine.ladder_manager import LadderManager, init_ladder_db
import backend.sports_engine.ladder_manager as ladder_manager_module
from backend.routes.engine_sports import sports_router


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    """Provides an isolated, hermetic SQLite database for each test."""
    test_db = tmp_path / "test_sports_ladder.db"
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


# =====================================================================
# 1. PRESET AND CUSTOM BANKROLL STAKES (START & RESET ENDPOINTS)
# =====================================================================

class TestPresetAndCustomBankrollStakes:
    """Verifies that preset and custom starting stakes are properly accepted and applied."""

    @pytest.mark.parametrize("preset_stake", [5.0, 10.0, 25.0, 50.0])
    def test_preset_stakes_via_query_param(self, test_client, isolated_db, preset_stake):
        """Tests preset starting stakes ($5, $10, $25, $50) via query parameter on /start."""
        uid = int(100 + preset_stake)
        resp = test_client.post(f"/api/engine/sports/ladder/start?starting_stake={preset_stake}&user_id={uid}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert float(data["starting_stake"]) == preset_stake
        assert float(data["current_bankroll"]) == preset_stake

        # Check DB active challenge
        active = LadderManager.get_active_challenge(uid)
        assert active is not None
        assert float(active["starting_stake"]) == preset_stake
        assert float(active["current_bankroll"]) == preset_stake

        # Check Step 1 initial wager matches starting_stake
        steps = LadderManager.get_ladder_steps(active["challenge_id"])
        step1 = next(s for s in steps if s["step_number"] == 1)
        assert float(step1["wager"]) == preset_stake
        assert float(step1["potential_payout"]) == round(preset_stake * 1.78, 2)
        assert step1["status"] == "PENDING"

    @pytest.mark.parametrize("custom_stake", [1.0, 15.50, 99.99, 100.0, 500.0, 10000.0])
    def test_custom_stakes_via_query_param(self, test_client, isolated_db, custom_stake):
        """Tests custom stakes ($1.00 min, $15.50, $100.00, $10,000.00 max) via query parameter."""
        uid = int(200 + custom_stake)
        resp = test_client.post(f"/api/engine/sports/ladder/start?starting_stake={custom_stake}&user_id={uid}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert float(data["starting_stake"]) == custom_stake
        assert float(data["current_bankroll"]) == custom_stake

        active = LadderManager.get_active_challenge(uid)
        assert active is not None
        assert float(active["starting_stake"]) == custom_stake
        assert float(active["current_bankroll"]) == custom_stake

    @pytest.mark.parametrize("reset_stake", [5.0, 10.0, 25.0, 50.0, 15.50, 100.0])
    def test_preset_and_custom_stakes_via_reset_endpoint(self, test_client, isolated_db, reset_stake):
        """Tests preset and custom stakes via /reset endpoint."""
        uid = int(300 + reset_stake)
        # First start a default $10 challenge
        test_client.post(f"/api/engine/sports/ladder/start?user_id={uid}")

        # Reset with new stake
        resp = test_client.post(f"/api/engine/sports/ladder/reset?starting_stake={reset_stake}&user_id={uid}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert float(data["starting_stake"]) == reset_stake
        assert float(data["current_bankroll"]) == reset_stake

        active = LadderManager.get_active_challenge(uid)
        assert float(active["starting_stake"]) == reset_stake
        assert float(active["current_bankroll"]) == reset_stake


# =====================================================================
# 2. TARGET PAYOUT FORMULA & PERSISTENCE
# =====================================================================

class TestTargetPayoutCalculations:
    """Verifies target payout matches S * 1.78^10 and persists in SQLite."""

    def test_target_payout_calculations_exact(self, test_client, isolated_db):
        """
        Target payout calculations match S * 1.78^10:
        $5 -> $1,596.59 ($1,596.50 exact float)
        $10 -> $3,193.18 ($3,193.01 exact float)
        $25 -> $7,982.95 ($7,982.52 exact float)
        $50 -> $15,965.90 ($15,965.04 exact float)
        """
        test_cases = [
            (5.0, 1596.59, 1596.50),
            (10.0, 3193.18, 3193.01),
            (25.0, 7982.95, 7982.52),
            (50.0, 15965.90, 15965.04),
            (15.50, 4949.43, 4949.16),
            (100.0, 31931.80, 31930.08),
        ]

        for stake, spec_nominal, exact_float in test_cases:
            uid = int(400 + stake * 10)
            resp = test_client.post(f"/api/engine/sports/ladder/start?starting_stake={stake}&user_id={uid}")
            assert resp.status_code == 200
            data = resp.json()

            calculated = float(data["target_payout"])
            expected_exact = round(stake * (1.78 ** 10), 2)
            # Target payout calculation matches S * 1.78^10
            assert calculated == expected_exact
            assert abs(calculated - exact_float) < 0.01
            # Within documentation nominal rounding tolerance
            assert abs(calculated - spec_nominal) < 2.00
            if stake in [5.0, 10.0, 25.0, 50.0]:
                assert abs(calculated - spec_nominal) < 1.00

            # Verify SQLite persistence directly
            active = LadderManager.get_active_challenge(uid)
            assert float(active["target_payout"]) == calculated
            assert float(active["starting_stake"]) == stake
            assert float(active["current_bankroll"]) == stake

    def test_persistence_in_sports_ladder_db(self, isolated_db):
        """Verifies raw SQLite table data has correct types and values."""
        chal = LadderManager.reset_challenge(user_id=499, starting_stake=75.50, auto_rollover=True)
        chal_id = chal["challenge_id"]

        with sqlite3.connect(isolated_db) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT starting_stake, current_bankroll, target_payout, status FROM sports_ladder_challenge WHERE challenge_id = ?", (chal_id,))
            row = cursor.fetchone()
            assert row is not None
            starting_stake, current_bankroll, target_payout, status = row
            assert isinstance(starting_stake, float)
            assert isinstance(current_bankroll, float)
            assert isinstance(target_payout, float)
            assert starting_stake == 75.50
            assert current_bankroll == 75.50
            assert target_payout == round(75.50 * (1.78 ** 10), 2)
            assert status == "ACTIVE"


# =====================================================================
# 3. INPUT VALIDATION ERRORS (HTTP 400)
# =====================================================================

class TestValidationErrors:
    """Tests validation of starting_stake on /start and /reset (1.0 <= stake <= 10000.0)."""

    @pytest.mark.parametrize("invalid_stake", [
        -10.0,
        -0.01,
        0.0,
        0.99,
        10000.01,
        50000.0,
        "negative",
        "abc",
        "",
    ])
    def test_validation_errors_query_params_start(self, test_client, invalid_stake):
        """Test validation errors on /start via query param."""
        resp = test_client.post(f"/api/engine/sports/ladder/start?starting_stake={invalid_stake}&user_id=501")
        assert resp.status_code == 400
        data = resp.json()
        assert data["detail"] == "starting_stake must be between $1.00 and $10,000.00"

    @pytest.mark.parametrize("invalid_stake", [
        -5.0,
        0.0,
        0.50,
        10001.0,
        "invalid_stake",
    ])
    def test_validation_errors_query_params_reset(self, test_client, invalid_stake):
        """Test validation errors on /reset via query param."""
        resp = test_client.post(f"/api/engine/sports/ladder/reset?starting_stake={invalid_stake}&user_id=502")
        assert resp.status_code == 400
        data = resp.json()
        assert data["detail"] == "starting_stake must be between $1.00 and $10,000.00"

    @pytest.mark.parametrize("invalid_payload", [
        {"starting_stake": -20.0},
        {"starting_stake": 0},
        {"starting_stake": 0.85},
        {"starting_stake": 10000.50},
        {"starting_stake": "not_a_number"},
        {"starting_stake": True},
        {"starting_stake": False},
    ])
    def test_validation_errors_json_body_start(self, test_client, invalid_payload):
        """Test validation errors on /start via JSON body."""
        resp = test_client.post("/api/engine/sports/ladder/start?user_id=503", json=invalid_payload)
        assert resp.status_code == 400
        data = resp.json()
        assert data["detail"] == "starting_stake must be between $1.00 and $10,000.00"

    @pytest.mark.parametrize("invalid_payload", [
        {"starting_stake": -1.0},
        {"starting_stake": 0.0},
        {"starting_stake": 15000.0},
        {"starting_stake": "text"},
        {"starting_stake": True},
    ])
    def test_validation_errors_json_body_reset(self, test_client, invalid_payload):
        """Test validation errors on /reset via JSON body."""
        resp = test_client.post("/api/engine/sports/ladder/reset?user_id=504", json=invalid_payload)
        assert resp.status_code == 400
        data = resp.json()
        assert data["detail"] == "starting_stake must be between $1.00 and $10,000.00"


# =====================================================================
# 4. STARTING STAKE MASKING BUG FIX & ARCHIVING
# =====================================================================

class TestStartingStakeMaskingBugFix:
    """
    Verifies that calling /start?starting_stake=25 after a previous $10 challenge:
    1. Correctly archives the old challenge (status = 'ARCHIVED', not 'PAUSED').
    2. get_active_challenge() queries only ('ACTIVE', 'WON_STEP').
    3. Returns starting_stake == 25.0, current_bankroll == 25.0, target_payout == round(25 * 1.78^10, 2).
    4. Step 1 wager == 25.0 in sports_ladder_steps (eliminating the masking bug).
    """

    def test_start_replaces_old_challenge_without_masking(self, test_client, isolated_db):
        uid = 601
        # 1. Start initial $10 challenge
        resp1 = test_client.post(f"/api/engine/sports/ladder/start?starting_stake=10.0&user_id={uid}")
        assert resp1.status_code == 200
        chal1 = resp1.json()["challenge"]
        chal1_id = chal1["challenge_id"]
        assert float(chal1["starting_stake"]) == 10.0
        assert float(chal1["current_bankroll"]) == 10.0

        # Step 1 wager for chal1
        steps1 = LadderManager.get_ladder_steps(chal1_id)
        assert len(steps1) >= 1
        assert float(steps1[0]["wager"]) == 10.0

        # 2. Now start a NEW challenge with $25 stake for the same user
        resp2 = test_client.post(f"/api/engine/sports/ladder/start?starting_stake=25.0&user_id={uid}")
        assert resp2.status_code == 200
        chal2 = resp2.json()["challenge"]
        chal2_id = chal2["challenge_id"]
        assert chal2_id != chal1_id

        # 3. Verify get_active_challenge() returns the NEW $25 challenge, NOT the old $10 challenge
        active = LadderManager.get_active_challenge(uid)
        assert active is not None
        assert active["challenge_id"] == chal2_id
        assert float(active["starting_stake"]) == 25.0
        assert float(active["current_bankroll"]) == 25.0
        assert float(active["target_payout"]) == round(25.0 * (1.78 ** 10), 2)

        # 4. Verify Step 1 record of the new challenge has wager == 25.0
        steps2 = LadderManager.get_ladder_steps(chal2_id)
        step1_new = next(s for s in steps2 if s["step_number"] == 1)
        assert float(step1_new["wager"]) == 25.0
        assert float(step1_new["potential_payout"]) == round(25.0 * 1.78, 2)
        assert step1_new["status"] == "PENDING"

        # 5. Verify the old challenge is marked 'ARCHIVED' (NOT 'PAUSED') in database
        with sqlite3.connect(isolated_db) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT status FROM sports_ladder_challenge WHERE challenge_id = ?", (chal1_id,))
            row = cursor.fetchone()
            assert row is not None
            assert row[0] == "ARCHIVED"
            assert row[0] != "PAUSED"

    def test_multiple_consecutive_resets_archive_history(self, test_client, isolated_db):
        """Verifies clean archiving over a sequence of stake updates: $10 -> $25 -> $50 -> $5."""
        uid = 602
        stakes = [10.0, 25.0, 50.0, 5.0]
        challenge_ids = []

        for stake in stakes:
            resp = test_client.post(f"/api/engine/sports/ladder/start?starting_stake={stake}&user_id={uid}")
            assert resp.status_code == 200
            data = resp.json()
            assert float(data["starting_stake"]) == stake
            challenge_ids.append(data["challenge_id"])

            # Verify active is always the current one
            active = LadderManager.get_active_challenge(uid)
            assert active["challenge_id"] == data["challenge_id"]
            assert float(active["starting_stake"]) == stake

        # All earlier challenges must be ARCHIVED
        with sqlite3.connect(isolated_db) as conn:
            cursor = conn.cursor()
            for old_id in challenge_ids[:-1]:
                cursor.execute("SELECT status FROM sports_ladder_challenge WHERE challenge_id = ?", (old_id,))
                assert cursor.fetchone()[0] == "ARCHIVED"
            # Final challenge is ACTIVE
            cursor.execute("SELECT status FROM sports_ladder_challenge WHERE challenge_id = ?", (challenge_ids[-1],))
            assert cursor.fetchone()[0] == "ACTIVE"


# =====================================================================
# 5. JSON BODY PAYLOAD SUPPORT
# =====================================================================

class TestJsonBodyPayloadSupport:
    """Verifies that /start and /reset accept JSON bodies with starting_stake and auto_rollover."""

    def test_start_with_json_body(self, test_client, isolated_db):
        """POST /start with {"starting_stake": 50, "auto_rollover": true}."""
        uid = 701
        payload = {"starting_stake": 50.0, "auto_rollover": True}
        resp = test_client.post(f"/api/engine/sports/ladder/start?user_id={uid}", json=payload)
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert float(data["starting_stake"]) == 50.0
        assert float(data["current_bankroll"]) == 50.0
        assert data["auto_rollover"] == 1

        active = LadderManager.get_active_challenge(uid)
        assert float(active["starting_stake"]) == 50.0
        assert active["auto_rollover"] == 1

    def test_start_with_json_body_auto_rollover_false(self, test_client, isolated_db):
        """POST /start with auto_rollover = false."""
        uid = 702
        payload = {"starting_stake": 25.0, "auto_rollover": False}
        resp = test_client.post(f"/api/engine/sports/ladder/start?user_id={uid}", json=payload)
        assert resp.status_code == 200
        data = resp.json()
        assert float(data["starting_stake"]) == 25.0
        assert data["auto_rollover"] == 0

        active = LadderManager.get_active_challenge(uid)
        assert active["auto_rollover"] == 0

    def test_reset_with_json_body(self, test_client, isolated_db):
        """POST /reset with JSON body payload."""
        uid = 703
        # Start initial challenge
        test_client.post(f"/api/engine/sports/ladder/start?user_id={uid}", json={"starting_stake": 10.0})

        # Reset with JSON body
        payload = {"starting_stake": 35.50, "auto_rollover": True}
        resp = test_client.post(f"/api/engine/sports/ladder/reset?user_id={uid}", json=payload)
        assert resp.status_code == 200
        data = resp.json()
        assert float(data["starting_stake"]) == 35.50
        assert float(data["current_bankroll"]) == 35.50
        assert float(data["target_payout"]) == round(35.50 * (1.78 ** 10), 2)

    def test_reset_without_stake_preserves_previous_stake(self, test_client, isolated_db):
        """POST /reset without starting_stake preserves previous challenge's starting_stake."""
        uid = 704
        # Start challenge with $50
        test_client.post(f"/api/engine/sports/ladder/start?user_id={uid}", json={"starting_stake": 50.0})

        # Reset without passing any stake
        resp = test_client.post(f"/api/engine/sports/ladder/reset?user_id={uid}", json={})
        assert resp.status_code == 200
        data = resp.json()
        # Should default to previous challenge's $50
        assert float(data["starting_stake"]) == 50.0
        assert float(data["current_bankroll"]) == 50.0


# =====================================================================
# 6. DIRECT LADDER MANAGER UNIT METHODS
# =====================================================================

class TestLadderManagerDirectUnitMethods:
    """Verifies LadderManager persistence methods directly."""

    def test_save_challenge_crud(self, isolated_db):
        """Verifies save_challenge persists accurately and handles updates."""
        chal = LadderManager.save_challenge(
            challenge_id="lad_test_crud_1",
            user_id=801,
            status="ACTIVE",
            current_step=1,
            starting_stake=30.0,
            current_bankroll=30.0,
            target_payout=round(30.0 * (1.78 ** 10), 2),
            auto_rollover=True
        )
        assert chal["challenge_id"] == "lad_test_crud_1"
        assert chal["starting_stake"] == 30.0
        assert chal["current_bankroll"] == 30.0

        # Update current bankroll and step
        updated = LadderManager.save_challenge(
            challenge_id="lad_test_crud_1",
            user_id=801,
            status="WON_STEP",
            current_step=2,
            starting_stake=30.0,
            current_bankroll=53.40,
            auto_rollover=False
        )
        assert updated["current_step"] == 2
        assert updated["current_bankroll"] == 53.40
        assert updated["auto_rollover"] == 0

    def test_get_or_create_respects_custom_stake_and_inserts_step1(self, isolated_db):
        """Verifies get_or_create_active_challenge creates challenge with custom stake and Step 1."""
        chal = LadderManager.get_or_create_active_challenge(user_id=802, starting_stake=45.0)
        assert float(chal["starting_stake"]) == 45.0
        assert float(chal["current_bankroll"]) == 45.0
        assert float(chal["target_payout"]) == round(45.0 * (1.78 ** 10), 2)

        steps = LadderManager.get_ladder_steps(chal["challenge_id"])
        step1 = next(s for s in steps if s["step_number"] == 1)
        assert float(step1["wager"]) == 45.0
        assert float(step1["potential_payout"]) == round(45.0 * 1.78, 2)
        assert step1["status"] == "PENDING"
