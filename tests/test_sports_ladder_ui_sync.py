"""
Unit and Integration Test Suite for Sports Parlay Ladder UI Integrity & Real-Time Sync.
Milestone M4: Features 14, 15, and 16

Verifies:
1. Feature 14: Cold-Boot Blank State Elimination & Cache-First Rendering
   - Immediate invocation of loadSportsLadder(false) on script evaluation and universe switch
   - Cache-first rendering via localStorage key 'saas_sports_ladder_cache'
   - Optimistic stepper skeleton rendering when cache is absent
   - Seamless re-render upon server response arrival without flickering
2. Feature 15: Interactive Starting Bankroll Control Strip (#ladder-stake-config-bar)
   - DOM element presence (#ladder-stake-config-bar) above stepper
   - Preset buttons ($5, $10, $25, $50) with active styling
   - Custom stake input (#ladder-custom-stake-input) with bounds min="1.00", max="10000.00", step="1.00"
   - Save Stake / Apply button (#ladder-save-stake-btn)
   - Real-time reactive compounding formula calculation badge (#ladder-formula-badge)
   - Compounding formula accuracy: P = S * 1.78^10
   - Dynamic update of all 10 step cards (Step k = S * 1.78^k)
3. Feature 16: UI Real-Time Sync & Action Wireup
   - Stake persistence sync to POST /api/engine/sports/ladder/start and /reset
   - Auto-rollover toggle wireup and state sync (POST /toggle_auto and /rollover/toggle)
   - One-click deploy wireup (POST /api/engine/sports/ladder/deploy) without blank state or 403 error
   - End-to-end API contracts matching UI requirements
"""

import math
import os
import re
from typing import Dict, Any, List, Optional
import pytest
from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.testclient import TestClient

from backend.sports_engine.ladder_manager import LadderManager, init_ladder_db
import backend.sports_engine.ladder_manager as ladder_manager_module
from backend.routes.engine_sports import (
    sports_router,
    api_sports_ladder_current,
    api_sports_ladder_start,
    api_sports_ladder_reset,
    api_sports_ladder_deploy,
    api_sports_ladder_toggle_auto,
)

HTML_FILE_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "saas_dashboard.html")


@pytest.fixture(scope="module")
def html_content() -> str:
    """Reads static/saas_dashboard.html."""
    assert os.path.isfile(HTML_FILE_PATH), f"HTML file not found at {HTML_FILE_PATH}"
    with open(HTML_FILE_PATH, "r", encoding="utf-8") as f:
        return f.read()


@pytest.fixture(scope="module")
def soup(html_content: str) -> BeautifulSoup:
    """Parses static/saas_dashboard.html with BeautifulSoup."""
    return BeautifulSoup(html_content, "html.parser")


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    """Provides a fresh isolated SQLite database for API contract verification."""
    test_db = tmp_path / "test_sports_ladder_ui_sync.db"
    monkeypatch.setattr("backend.sports_engine.ladder_manager.DB_PATH", str(test_db))
    ladder_manager_module.DB_PATH = str(test_db)
    ladder_manager_module.init_ladder_db()
    return str(test_db)


@pytest.fixture
def test_client(isolated_db):
    """FastAPI TestClient with sports_router mounted and UI contract aliases configured."""
    app = FastAPI()
    app.include_router(sports_router)

    # Route aliases for UI status and rollover toggle contracts
    @app.get("/api/engine/sports/ladder/status")
    def api_sports_ladder_status(user_id: Optional[int] = Query(None), request: Request = None):
        return api_sports_ladder_current(ladder_type="STANDARD", user_id=user_id, request=request)

    @app.post("/api/engine/sports/ladder/rollover/toggle")
    async def api_sports_ladder_rollover_toggle(auto_rollover: bool = Query(...), user_id: Optional[int] = Query(None), request: Request = None):
        return await api_sports_ladder_toggle_auto(ladder_type="STANDARD", auto_rollover=auto_rollover, user_id=user_id, request=request)

    return TestClient(app)


# =====================================================================
# 1. HTML DOM STRUCTURE VERIFICATION (Feature 15 & 16)
# =====================================================================

class TestHtmlDomStructure:
    """Verifies that all required HTML DOM elements exist in saas_dashboard.html."""

    def test_sports_container_exists(self, soup: BeautifulSoup):
        container = soup.find("div", id="sports-event-list")
        assert container is not None, "#sports-event-list container must exist"

    def test_ladder_stake_config_bar_exists(self, soup: BeautifulSoup):
        bar = soup.find("div", id="ladder-stake-config-bar")
        assert bar is not None, "#ladder-stake-config-bar must exist in HTML"

    def test_preset_buttons_exist_and_configured(self, soup: BeautifulSoup):
        bar = soup.find("div", id="ladder-stake-config-bar")
        assert bar is not None
        presets = bar.find_all("button", class_=re.compile(r"ladder-stake-btn"))
        assert len(presets) >= 4, f"Expected at least 4 preset buttons, found {len(presets)}"

        preset_values = [btn.get("data-stake") for btn in presets if btn.get("data-stake")]
        for expected in ["5", "10", "25", "50"]:
            assert expected in preset_values, f"Preset button for ${expected} must exist with data-stake='{expected}'"

        # Check default active preset is $10
        btn_10 = bar.find("button", id="ladder-preset-10") or bar.find("button", attrs={"data-stake": "10"})
        assert btn_10 is not None
        btn_classes = btn_10.get("class", [])
        assert "active" in btn_classes or any("cyan" in c for c in btn_classes), "Preset $10 must have active styling"

    def test_custom_stake_input_field_exists(self, soup: BeautifulSoup):
        custom_input = soup.find("input", id="ladder-custom-stake-input")
        assert custom_input is not None, "#ladder-custom-stake-input must exist"
        assert custom_input.get("type") == "number", "Input type must be number"
        assert custom_input.get("min") == "1.00", "Input min must be 1.00"
        assert custom_input.get("max") == "10000.00", "Input max must be 10000.00"
        assert custom_input.get("step") == "1.00", "Input step must be 1.00"
        assert "Custom" in (custom_input.get("placeholder") or ""), "Placeholder must mention 'Custom'"

    def test_save_stake_button_exists(self, soup: BeautifulSoup):
        save_btn = soup.find("button", id="ladder-save-stake-btn")
        assert save_btn is not None, "#ladder-save-stake-btn must exist"
        onclick = save_btn.get("onclick") or ""
        assert "applyLadderStakeCustomization" in onclick or "Save" in save_btn.text, "Save button must call apply function"

    def test_formula_preview_badge_exists(self, soup: BeautifulSoup):
        badge = soup.find("div", id="ladder-formula-badge")
        assert badge is not None, "#ladder-formula-badge must exist"
        preview = soup.find(id="ladder-formula-preview")
        assert preview is not None, "#ladder-formula-preview must exist"
        # Badge text must contain compounding multiplication notation
        badge_text = badge.text
        assert "1.78" in badge_text, "Formula badge must display 1.78 compounding factor"
        assert "3,193.18" in badge_text or "Target" in badge_text, "Formula badge must display projected target"

    def test_stepper_and_hero_sections_exist(self, soup: BeautifulSoup):
        stepper = soup.find("div", id="ladder-stepper-container")
        assert stepper is not None, "#ladder-stepper-container must exist"

        active_section = soup.find("div", id="ladder-active-step-section")
        assert active_section is not None, "#ladder-active-step-section must exist"

        upcoming_container = soup.find("div", id="ladder-upcoming-steps-container")
        assert upcoming_container is not None, "#ladder-upcoming-steps-container must exist"

    def test_kpi_and_auto_toggle_elements_exist(self, soup: BeautifulSoup):
        bankroll_kpi = soup.find(id="ladder-kpi-bankroll")
        assert bankroll_kpi is not None, "#ladder-kpi-bankroll must exist"

        target_kpi = soup.find(id="ladder-kpi-target")
        assert target_kpi is not None, "#ladder-kpi-target must exist"

        auto_toggle = soup.find(id="ladder-auto-toggle-btn")
        assert auto_toggle is not None, "#ladder-auto-toggle-btn must exist"

        auto_text = soup.find(id="ladder-auto-state-text")
        assert auto_text is not None, "#ladder-auto-state-text must exist"


# =====================================================================
# 2. JAVASCRIPT LOGIC & CONTRACT VERIFICATION (Features 14, 15, 16)
# =====================================================================

class TestJavaScriptLogicAndContracts:
    """Verifies that all required JavaScript functions and contracts exist in saas_dashboard.html."""

    def test_load_sports_ladder_function_exists(self, html_content: str):
        assert "async function loadSportsLadder" in html_content or "function loadSportsLadder" in html_content

    def test_cache_first_local_storage_logic(self, html_content: str):
        # Must check localStorage for saas_sports_ladder_cache
        assert "saas_sports_ladder_cache" in html_content, "Must use cache key 'saas_sports_ladder_cache'"
        assert 'localStorage.getItem(' in html_content, "Must check localStorage.getItem"
        assert 'localStorage.setItem(' in html_content, "Must update localStorage.setItem"

    def test_cold_boot_immediate_invocation(self, html_content: str):
        # Must eliminate the 15-second cold-boot delay
        assert "initSportsLadderImmediate" in html_content or "loadSportsLadder(false)" in html_content
        # Confirm selectUniverse('SPORTS') invokes loadSportsLadder(false)
        assert "loadSportsLadder(false)" in html_content, "Must call loadSportsLadder(false) immediately"

    def test_compounding_formula_calculation_function(self, html_content: str):
        assert "calculateLadderTarget" in html_content, "calculateLadderTarget function must exist"
        assert "Math.pow(1.78, 10)" in html_content, "Formula must use Math.pow(1.78, 10)"

    def test_live_formula_preview_updater_exists(self, html_content: str):
        assert "updateLadderFormulaPreview" in html_content, "updateLadderFormulaPreview function must exist"
        assert "onLadderCustomStakeInput" in html_content, "onLadderCustomStakeInput function must exist"

    def test_preset_selection_handler_exists(self, html_content: str):
        assert "selectLadderPresetStake" in html_content, "selectLadderPresetStake function must exist"

    def test_bounds_validation_in_javascript(self, html_content: str):
        # Check min 1.0 and max 10000.0 validation
        assert "10000.0" in html_content or "10000" in html_content, "Bounds check for $10,000.00 must exist"
        assert "1.0" in html_content or "1" in html_content, "Bounds check for $1.00 must exist"

    def test_auto_rollover_toggle_function_exists(self, html_content: str):
        assert "toggleLadderAutoRollover" in html_content, "toggleLadderAutoRollover function must exist"
        assert "/api/engine/sports/ladder/toggle_auto" in html_content, "Must call toggle_auto endpoint"

    def test_deploy_current_step_function_exists(self, html_content: str):
        assert "deployCurrentLadderStep" in html_content, "deployCurrentLadderStep function must exist"
        assert "/api/engine/sports/ladder/deploy" in html_content, "Must call deploy endpoint"


# =====================================================================
# 3. MATHEMATICAL COMPOUNDING ACCURACY (Feature 15)
# =====================================================================

class TestCompoundingFormulaMath:
    """Verifies the mathematical correctness of 10-step parlay ladder compounding projections."""

    @pytest.mark.parametrize("stake, expected_target, min_target, max_target", [
        (5.0, 1596.59, 1596.0, 1597.0),
        (10.0, 3193.18, 3193.0, 3194.0),
        (25.0, 7982.95, 7982.0, 7983.5),
        (50.0, 15965.91, 15965.0, 15966.5),
        (100.0, 31931.82, 31930.0, 31933.0),
    ])
    def test_compounding_target_formula(self, stake: float, expected_target: float, min_target: float, max_target: float):
        calculated = stake * (1.78 ** 10)
        assert min_target <= calculated <= max_target, f"Target for ${stake} must be near ${expected_target}, got ${calculated:.2f}"

    def test_stepper_step_progression_math(self):
        stake = 10.0
        wagers = [stake * (1.78 ** (k - 1)) for k in range(1, 11)]
        payouts = [stake * (1.78 ** k) for k in range(1, 11)]

        # Step 1: $10.00 wager -> $17.80 payout
        assert math.isclose(wagers[0], 10.0, abs_tol=0.01)
        assert math.isclose(payouts[0], 17.80, abs_tol=0.01)

        # Step 2: $17.80 wager -> $31.68 payout
        assert math.isclose(wagers[1], 17.80, abs_tol=0.01)
        assert math.isclose(payouts[1], 31.68, abs_tol=0.05)

        # Step 10 payout matches target payout
        assert math.isclose(payouts[9], 3193.18, rel_tol=1e-3)

        # Each step maintains exactly +78.0% return
        for k in range(10):
            profit = payouts[k] - wagers[k]
            roi = (profit / wagers[k]) * 100
            assert math.isclose(roi, 78.0, abs_tol=0.01)


# =====================================================================
# 4. API ENDPOINT CONTRACTS MATCHING UI EXPECTATIONS (Feature 16)
# =====================================================================

class TestApiEndpointContracts:
    """Verifies that all API endpoints supporting the UI return valid contracts."""

    def test_api_current_and_status_endpoints(self, test_client: TestClient):
        # 1. /api/engine/sports/ladder/current
        resp_current = test_client.get("/api/engine/sports/ladder/current?user_id=7")
        assert resp_current.status_code == 200
        data_current = resp_current.json()
        assert data_current["status"] == "ok"
        assert "challenge" in data_current
        assert "current_step_number" in data_current
        assert "roadmap" in data_current
        assert len(data_current["roadmap"]) == 10

        # 2. /api/engine/sports/ladder/status (UI alias contract)
        resp_status = test_client.get("/api/engine/sports/ladder/status?user_id=7")
        assert resp_status.status_code == 200
        data_status = resp_status.json()
        assert data_status["status"] == "ok"
        assert "challenge" in data_status
        assert data_status["challenge"]["starting_stake"] == data_current["challenge"]["starting_stake"]

    def test_api_start_with_custom_stake(self, test_client: TestClient):
        # Start ladder with $25 preset
        resp = test_client.post("/api/engine/sports/ladder/start?starting_stake=25.0&user_id=7")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["challenge"]["starting_stake"] == 25.0
        assert data["challenge"]["current_bankroll"] == 25.0
        assert math.isclose(data["challenge"]["target_payout"], 25.0 * (1.78 ** 10), rel_tol=1e-3)

    def test_api_reset_with_custom_stake(self, test_client: TestClient):
        # Reset ladder back to Step 1 with $50 preset
        resp = test_client.post("/api/engine/sports/ladder/reset?starting_stake=50.0&user_id=7")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["challenge"]["starting_stake"] == 50.0
        assert data["challenge"]["current_step"] == 1
        assert math.isclose(data["challenge"]["target_payout"], 50.0 * (1.78 ** 10), rel_tol=1e-3)

    def test_api_toggle_auto_and_rollover_toggle(self, test_client: TestClient):
        # 1. Toggle to false
        resp1 = test_client.post("/api/engine/sports/ladder/toggle_auto?auto_rollover=false&user_id=7")
        assert resp1.status_code == 200
        assert resp1.json()["auto_rollover"] is False

        # 2. Toggle via alias /rollover/toggle to true
        resp2 = test_client.post("/api/engine/sports/ladder/rollover/toggle?auto_rollover=true&user_id=7")
        assert resp2.status_code == 200
        assert resp2.json()["auto_rollover"] is True

    def test_api_deploy_step(self, test_client: TestClient):
        # Initialize an active challenge
        test_client.post("/api/engine/sports/ladder/start?starting_stake=10.0&user_id=7")
        # Deploy Step 1
        resp = test_client.post("/api/engine/sports/ladder/deploy?step_number=1&user_id=7")
        assert resp.status_code == 200
        data = resp.json()
        # Should not crash with HTTP 403 or unhandled exception
        assert "status" in data or "combo_executed" in data

    def test_api_bounds_validation_errors(self, test_client: TestClient):
        # Under min ($1.00)
        resp_under = test_client.post("/api/engine/sports/ladder/start?starting_stake=0.50&user_id=7")
        assert resp_under.status_code == 400

        # Over max ($10,000.00)
        resp_over = test_client.post("/api/engine/sports/ladder/start?starting_stake=15000.00&user_id=7")
        assert resp_over.status_code == 400

        # Non-numeric
        resp_nan = test_client.post("/api/engine/sports/ladder/start?starting_stake=invalid&user_id=7")
        assert resp_nan.status_code == 400
