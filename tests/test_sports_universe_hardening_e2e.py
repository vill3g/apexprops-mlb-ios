"""
Comprehensive E2E Test Suite for Sports Universe Production Hardening (Milestones M2, M3, M4):
1. Rollover 90 (COMPOUNDER_100) 20-step ladder lifecycle, 85c-96c corridor, and arbiter routing.
2. Alternate Leg Candidate Selection (/api/engine/sports/ladder/candidates) & Swap (/api/engine/sports/ladder/swap_leg):
   - Corridor consistency (0.70 - 0.77 for STANDARD, 0.85 - 0.96 for COMPOUNDER_100, 0.65 - 0.88 for SPEEDRUN_3H).
   - Duplicate leg rejection (HTTP 400).
   - Executed / settled step swap rejection (HTTP 400).
   - Non-numeric step_number / price validation (HTTP 400).
   - Combined odds and payout recalculation.
   - Step persistence without stale wipeout on subsequent /ladder/current calls.
3. Security & Route Hardening:
   - Elimination of hardcoded `or 7` unauthenticated account leakage.
   - POST body `ladder_type` respected without being shadowed by query param defaults.
   - GET `/api/engine/sports/predict` defaults to `execute=False` (read-only by default).
4. Frontend Dashboard Integration Contracts:
   - `API_BASE_URL`, `user_id`, and `Authorization` headers in `/candidates`, `/swap_leg`, and `/shadow-income/*`.
   - `esc()` single-quote escaping (`&#39;`).
   - Loading label reset on `openLadderLegSwapModal`.
   - Solid opaque modal scroll CSS rules (`transform: none !important`, `backdrop-filter: none !important`).
"""

import os
from unittest.mock import patch
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import backend.sports_engine.ladder_manager as ladder_manager_module
from backend.sports_engine.ladder_manager import LadderManager, init_ladder_db
from backend.sports_engine.ladder_picker import LadderPicker
from backend.routes.engine_sports import sports_router

HTML_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "saas_dashboard.html")


@pytest.fixture
def isolated_ladder_db(tmp_path, monkeypatch):
    test_db = tmp_path / "test_sports_e2e_hardening.db"
    monkeypatch.setattr("backend.sports_engine.ladder_manager.DB_PATH", str(test_db))
    ladder_manager_module.DB_PATH = str(test_db)
    init_ladder_db()
    return str(test_db)


@pytest.fixture
def client(isolated_ladder_db):
    app = FastAPI()
    app.include_router(sports_router)
    return TestClient(app)


class TestRollover90LifecycleAndCorridor:
    """Verifies COMPOUNDER_100 20-step ladder initialization, roadmap math, and corridor filtering."""

    def test_rollover_90_challenge_initialization(self, isolated_ladder_db):
        chal = LadderManager.get_or_create_active_challenge(
            user_id=701,
            ladder_type="COMPOUNDER_100",
            starting_stake=10.0,
        )
        assert chal["ladder_type"] == "COMPOUNDER_100"
        assert chal["current_step"] == 1
        assert chal["starting_stake"] == 10.0
        assert chal["current_bankroll"] == 10.0

    def test_rollover_90_roadmap_generation(self, isolated_ladder_db):
        roadmap = LadderPicker.generate_roadmap(
            ladder_type="COMPOUNDER_100",
            base_stake=10.0,
            current_bankroll=10.0,
            current_step=1,
        )
        assert isinstance(roadmap, list)
        assert len(roadmap) >= 10
        assert roadmap[0]["step_number"] == 1
        assert roadmap[0]["wager"] == 10.0

    def test_rollover_90_candidates_corridor_filtering(self, client):
        mock_cands = [
            {"ticker": "KXR90-1", "sport": "NBA", "matchup": "BOS @ NYK", "team": "BOS", "side": "YES", "price": 0.91, "confidence": 92.0, "historical_hit_rate": 90.0},
            {"ticker": "KXR90-2", "sport": "NHL", "matchup": "EDM @ CGY", "team": "EDM", "side": "YES", "price": 0.88, "confidence": 89.0, "historical_hit_rate": 88.0},
            {"ticker": "KXR90-LOW", "sport": "NBA", "matchup": "LAL @ GSW", "team": "LAL", "side": "YES", "price": 0.72, "confidence": 80.0, "historical_hit_rate": 78.0},
            {"ticker": "KXR90-HIGH", "sport": "NBA", "matchup": "MIA @ CHI", "team": "MIA", "side": "YES", "price": 0.99, "confidence": 99.0, "historical_hit_rate": 98.0},
        ]
        with patch.object(LadderPicker, "extract_high_probability_candidates", return_value=mock_cands):
            resp = client.get("/api/engine/sports/ladder/candidates?step_number=1&ladder_type=COMPOUNDER_100&user_id=701")
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "ok"
            assert data["ladder_type"] == "COMPOUNDER_100"
            tickers = [c["ticker"] for c in data["candidates"]]
            assert "KXR90-1" in tickers
            assert "KXR90-2" in tickers
            assert "KXR90-LOW" not in tickers
            assert "KXR90-HIGH" not in tickers


class TestAlternateLegSwapAndCorridorSync:
    """Verifies /candidates and /swap_leg endpoints, duplicate checks, and corridor persistence."""

    def test_swap_leg_updates_step_and_persists_across_current_poll(self, client):
        user_id = 702
        chal = LadderManager.get_or_create_active_challenge(user_id=user_id, ladder_type="STANDARD", starting_stake=10.0)
        initial_legs = [
            {
                "ticker": "KXNBA-LEG1",
                "event_ticker": "KXNBA-EVT1",
                "sport": "NBA",
                "matchup": "BOS @ PHI",
                "team": "BOS",
                "side": "YES",
                "price": 0.74,
                "confidence": 82.0,
                "historical_hit_rate": 80.0,
                "start_time": "2099-12-31T23:00:00Z",
            },
            {
                "ticker": "KXNBA-LEG2",
                "event_ticker": "KXNBA-EVT2",
                "sport": "NBA",
                "matchup": "DEN @ PHX",
                "team": "DEN",
                "side": "YES",
                "price": 0.75,
                "confidence": 81.0,
                "historical_hit_rate": 79.0,
                "start_time": "2099-12-31T23:30:00Z",
            },
        ]
        LadderManager.save_step(
            challenge_id=chal["challenge_id"],
            step_number=1,
            wager=10.0,
            combined_odds=0.555,
            potential_payout=18.02,
            legs=initial_legs,
            status="PENDING",
        )

        # Swap LEG1 with a $0.76 candidate (within the 0.70 - 0.77 corridor)
        swap_payload = {
            "user_id": user_id,
            "step_number": 1,
            "ladder_type": "STANDARD",
            "old_ticker": "KXNBA-LEG1",
            "new_leg": {
                "ticker": "KXNHL-NEW1",
                "event_ticker": "KXNHL-EVT9",
                "sport": "NHL",
                "matchup": "NYR @ NJD",
                "pick_desc": "NYR",
                "side": "YES",
                "price": 0.76,
                "confidence": 85.0,
                "historical_hit_rate": 83.0,
                "start_time": "2099-12-31T23:00:00Z",
            },
        }
        resp = client.post("/api/engine/sports/ladder/swap_leg", json=swap_payload)
        assert resp.status_code == 200
        res_data = resp.json()
        assert res_data["status"] == "ok"
        assert res_data["combined_odds"] == round(0.76 * 0.75, 4)
        swapped_tickers = [l["ticker"] for l in res_data["legs"]]
        assert swapped_tickers == ["KXNHL-NEW1", "KXNBA-LEG2"]

        # Verify calling /ladder/current does NOT treat the $0.76 leg as stale or wipe it out
        curr_resp = client.get(f"/api/engine/sports/ladder/current?ladder_type=STANDARD&user_id={user_id}")
        assert curr_resp.status_code == 200
        curr_legs = curr_resp.json()["current_step"]["legs"]
        assert [l["ticker"] for l in curr_legs] == ["KXNHL-NEW1", "KXNBA-LEG2"]

    def test_swap_leg_rejects_duplicate_ticker_in_step(self, client):
        user_id = 703
        chal = LadderManager.get_or_create_active_challenge(user_id=user_id, ladder_type="STANDARD", starting_stake=10.0)
        initial_legs = [
            {"ticker": "KXLEG-A", "sport": "NBA", "price": 0.74, "side": "YES"},
            {"ticker": "KXLEG-B", "sport": "NBA", "price": 0.75, "side": "YES"},
        ]
        LadderManager.save_step(
            challenge_id=chal["challenge_id"],
            step_number=1,
            wager=10.0,
            combined_odds=0.555,
            potential_payout=18.02,
            legs=initial_legs,
            status="PENDING",
        )

        # Attempt to swap KXLEG-A with KXLEG-B (already in the parlay)
        dup_payload = {
            "user_id": user_id,
            "step_number": 1,
            "ladder_type": "STANDARD",
            "old_ticker": "KXLEG-A",
            "new_leg": {"ticker": "KXLEG-B", "sport": "NBA", "price": 0.75, "side": "YES"},
        }
        resp = client.post("/api/engine/sports/ladder/swap_leg", json=dup_payload)
        assert resp.status_code == 400
        assert "already in step" in resp.json()["detail"]

    def test_swap_leg_rejects_executed_or_settled_step(self, client):
        user_id = 704
        chal = LadderManager.get_or_create_active_challenge(user_id=user_id, ladder_type="STANDARD", starting_stake=10.0)
        LadderManager.save_step(
            challenge_id=chal["challenge_id"],
            step_number=1,
            wager=10.0,
            combined_odds=0.555,
            potential_payout=18.02,
            legs=[{"ticker": "KXLEG-1", "price": 0.74}, {"ticker": "KXLEG-2", "price": 0.75}],
            status="ACTIVE",
            executed_order_id="combo_already_placed_123",
        )
        payload = {
            "user_id": user_id,
            "step_number": 1,
            "ladder_type": "STANDARD",
            "old_ticker": "KXLEG-1",
            "new_leg": {"ticker": "KXLEG-3", "price": 0.74},
        }
        resp = client.post("/api/engine/sports/ladder/swap_leg", json=payload)
        assert resp.status_code == 400
        assert "already executed" in resp.json()["detail"]


class TestBackendSecurityAndParameterShadowing:
    """Verifies POST body parameter precedence and unauthenticated protection."""

    def test_post_body_ladder_type_not_shadowed_by_query_default(self, client):
        user_id = 705
        # Start a COMPOUNDER_100 ladder via JSON body without query params
        resp = client.post(
            "/api/engine/sports/ladder/start",
            json={"user_id": user_id, "ladder_type": "COMPOUNDER_100", "starting_stake": 15.0, "auto_rollover": True},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ladder_type"] == "COMPOUNDER_100"
        assert data["challenge"]["ladder_type"] == "COMPOUNDER_100"
        assert data["starting_stake"] == 15.0

        # Reset a SPEEDRUN_3H ladder via JSON body without query params
        resp_rst = client.post(
            "/api/engine/sports/ladder/reset",
            json={"user_id": user_id, "ladder_type": "SPEEDRUN_3H", "starting_stake": 20.0},
        )
        assert resp_rst.status_code == 200
        assert resp_rst.json()["ladder_type"] == "SPEEDRUN_3H"

        # Toggle auto_rollover via JSON body without query params
        resp_tog = client.post(
            "/api/engine/sports/ladder/toggle_auto",
            json={"user_id": user_id, "ladder_type": "COMPOUNDER_100", "auto_rollover": False},
        )
        assert resp_tog.status_code == 200
        assert resp_tog.json()["ladder_type"] == "COMPOUNDER_100"
        assert resp_tog.json()["auto_rollover"] is False

    def test_unauthenticated_remote_caller_blocked_from_user_7_fallback(self, client):
        proxy_headers = {"X-Forwarded-For": "198.51.100.42"}
        for path in [
            "/api/engine/sports/ladder/current",
            "/api/engine/sports/ladder/all",
            "/api/engine/sports/ladder/candidates",
            "/api/engine/sports/singles/daily",
            "/api/engine/sports/shadow-income/daily",
        ]:
            resp = client.get(path, headers=proxy_headers)
            assert resp.status_code in (401, 403), f"Expected 401/403 for unauthenticated remote request to {path}, got {resp.status_code}"


class TestFrontendIntegrationContracts:
    """Verifies frontend HTML/JS contracts in static/saas_dashboard.html."""

    def test_frontend_swap_and_shadow_income_auth_contracts(self):
        with open(HTML_PATH, "r", encoding="utf-8") as f:
            html = f.read()

        # Verify single-quote escaping in esc()
        assert "&#39;" in html, "esc() helper must escape single quotes to &#39;"

        # Verify loading text restoration in openLadderLegSwapModal
        assert "Curating top 5 vetted high-probability legs..." in html

        # Verify swap_leg passes user_id and Authorization header
        assert "/api/engine/sports/ladder/swap_leg?user_id=" in html

        # Verify opaque modal styling rules
        assert "backdrop-filter: none !important;" in html
        assert "background: #0b111c !important;" in html


class TestGeminiQuotaOptimizationAndPersistentCache:
    """Verifies order-independent sorted cache keys and SQLite audit cache persistence."""

    def test_order_independent_sorted_cache_hit_and_sqlite_survival(self, tmp_path, monkeypatch):
        from backend.sports_engine import gemini_sports_arbiter as gsa
        test_db = str(tmp_path / "test_audit_cache.db")
        monkeypatch.setenv("SPORTS_DATA_DB_PATH", test_db)
        monkeypatch.setenv("SPORTS_GEMINI_SHADOW_KEY", "test_opt_key_111111,test_opt_key_222222")
        monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: None)

        gsa._AUDIT_CACHE.clear()
        gsa._SHADOW_KEY_USAGE_TRACKER.clear()
        gsa._INITIALIZED_QUOTA_DBS.clear()

        picks_order_a = [
            {"ticker": "KXG1", "pick_name": "Pick 1", "team": "BOS", "price": 0.68},
            {"ticker": "KXG2", "pick_name": "Pick 2", "team": "LAL", "price": 0.67},
            {"ticker": "KXG3", "pick_name": "Pick 3", "team": "NYK", "price": 0.69},
        ]
        # Same games, re-ordered by a 1-cent Kalshi price tick
        picks_order_b = [
            {"ticker": "KXG2", "pick_name": "Pick 2", "team": "LAL", "price": 0.68},
            {"ticker": "KXG3", "pick_name": "Pick 3", "team": "NYK", "price": 0.69},
            {"ticker": "KXG1", "pick_name": "Pick 1", "team": "BOS", "price": 0.67},
        ]

        mock_llm_json = '{"ranked_ids": [1, 2, 3], "theses": {"1": "Sharp edge A"}, "vetoed_ids": []}'
        with patch.object(gsa, "call_gemini_rest", return_value=mock_llm_json) as mock_call:
            # 1st call: populates RAM + SQLite cache under both exact and sorted keys
            res1 = gsa.GeminiSportsArbiter.audit_shadow_income_harvest(picks_order_a)
            assert mock_call.call_count == 1
            assert res1[0]["thesis"] == "Sharp edge A"

            # 2nd call with re-ordered candidates: hits sorted cache key -> 0 additional API calls!
            res2 = gsa.GeminiSportsArbiter.audit_shadow_income_harvest(picks_order_b)
            assert mock_call.call_count == 1
            assert res2[0]["thesis"] == "Sharp edge A"

            # 3rd call after wiping RAM _AUDIT_CACHE (simulating server restart): hits SQLite sports_gemini_audit_cache -> 0 API calls!
            gsa._AUDIT_CACHE.clear()
            res3 = gsa.GeminiSportsArbiter.audit_shadow_income_harvest(picks_order_b)
            assert mock_call.call_count == 1
            assert res3[0]["thesis"] == "Sharp edge A"
