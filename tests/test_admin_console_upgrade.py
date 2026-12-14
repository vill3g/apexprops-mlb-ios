import os
import sys
import pytest
from fastapi.testclient import TestClient

# Ensure repo root is on sys.path
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from backend.main import app
from backend.auth.admin_routes import require_admin_auth

client = TestClient(app)


@pytest.fixture(autouse=True)
def override_admin_auth():
    """Mock admin authentication for test requests."""
    app.dependency_overrides[require_admin_auth] = lambda: {"owner": True, "user_id": 7}
    yield
    app.dependency_overrides.pop(require_admin_auth, None)


def test_admin_list_users_telemetry():
    """Verify that GET /api/admin/users includes multi-universe and ladder telemetry."""
    response = client.get("/api/admin/users")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["success"] is True
    assert "users" in data
    assert len(data["users"]) > 0

    for user in data["users"]:
        assert "id" in user
        assert "username" in user
        assert "universe_stats" in user, f"Missing universe_stats in user {user['id']}"
        u_stats = user["universe_stats"]
        assert "crypto" in u_stats
        assert "sports" in u_stats
        assert "investments" in u_stats

        assert "sports_balance" in user
        assert "has_active_ladder" in user
        assert "primary_ladder" in user
        assert "ladder_challenges" in user

    # User 2 or User 7 should have an active ladder on record
    users_with_ladders = [u for u in data["users"] if u.get("has_active_ladder")]
    assert len(users_with_ladders) > 0, "Expected at least one user with an active ladder"
    
    first_ladder_user = users_with_ladders[0]
    lad = first_ladder_user["primary_ladder"]
    assert lad is not None
    assert "current_step" in lad
    assert "max_steps" in lad
    assert "current_bankroll" in lad
    assert "target_payout" in lad
    assert "progress_pct" in lad


def test_admin_user_ladder_details():
    """Verify that GET /api/admin/users/{user_id}/ladder returns challenge progression and step legs."""
    # Target User 2 (IppoLang60) or User 7
    target_uid = 2
    response = client.get(f"/api/admin/users/{target_uid}/ladder")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["success"] is True
    assert data["user_id"] == target_uid
    assert "challenges" in data
    assert "sports_balance" in data

    # Check COMPOUNDER_100 challenge
    chal_90 = data["challenges"].get("COMPOUNDER_100")
    if chal_90:
        assert chal_90["ladder_type"] == "COMPOUNDER_100"
        assert chal_90["max_steps"] == 20
        assert chal_90["current_step"] >= 1
        assert "steps" in chal_90
        assert isinstance(chal_90["steps"], list)


def test_admin_ladder_toggle_and_reset():
    """Verify admin ladder controls: auto-rollover toggle and reset to Step 1."""
    # Create or reset a test ladder for user 2 on STANDARD ladder
    reset_resp = client.post(
        "/api/admin/users/2/ladder/reset",
        json={"ladder_type": "STANDARD", "starting_stake": 10.0, "auto_rollover": True}
    )
    assert reset_resp.status_code == 200, reset_resp.text
    reset_data = reset_resp.json()
    assert reset_data["success"] is True
    chal = reset_data["challenge"]
    assert chal["current_step"] == 1
    assert float(chal["starting_stake"]) == 10.0
    assert chal["ladder_type"] == "STANDARD"

    # Test toggling auto-rollover
    toggle_resp = client.post(
        "/api/admin/users/2/ladder/toggle_auto",
        json={"challenge_id": chal["challenge_id"], "ladder_type": "STANDARD", "auto_rollover": False}
    )
    assert toggle_resp.status_code == 200, toggle_resp.text
    toggle_data = toggle_resp.json()
    assert toggle_data["success"] is True
    assert toggle_data["challenge"]["auto_rollover"] == 0

    # Toggle back
    toggle_back = client.post(
        "/api/admin/users/2/ladder/toggle_auto",
        json={"challenge_id": chal["challenge_id"], "ladder_type": "STANDARD", "auto_rollover": True}
    )
    assert toggle_back.status_code == 200
    assert toggle_back.json()["challenge"]["auto_rollover"] == 1


def test_admin_change_starting_stake():
    """Verify that admin can change starting stake directly on a ladder challenge and via user config."""
    from backend.sports_engine.ladder_manager import LadderManager

    # 1. Direct ladder stake update via /api/admin/users/{user_id}/ladder/stake
    stake_resp = client.post(
        "/api/admin/users/2/ladder/stake",
        json={"ladder_type": "COMPOUNDER_100", "starting_stake": 15.0}
    )
    assert stake_resp.status_code == 200, stake_resp.text
    stake_data = stake_resp.json()
    assert stake_data["success"] is True
    chal = stake_data["challenge"]
    assert float(chal["starting_stake"]) == 15.0
    assert chal["ladder_type"] == "COMPOUNDER_100"
    expected_payout = round(15.0 * (2.0 ** 20), 2)
    assert float(chal["target_payout"]) == expected_payout

    # 2. Verify propagation via user config update (/api/admin/users/{user_id}/config)
    cfg_resp = client.post(
        "/api/admin/users/2/config",
        json={"sports_max_wager": 25.0}
    )
    assert cfg_resp.status_code == 200, cfg_resp.text

    active_90 = LadderManager.get_active_challenge(2, "COMPOUNDER_100")
    assert active_90 is not None
    assert float(active_90["starting_stake"]) == 25.0

    # Reset back to standard default
    client.post("/api/admin/users/2/ladder/stake", json={"ladder_type": "COMPOUNDER_100", "starting_stake": 10.0})


def test_admin_trade_audit_universe_filter():
    """Verify universe filtering and tagging on GET /api/admin/trades."""
    # 1. Global trades
    resp_all = client.get("/api/admin/trades?limit=100")
    assert resp_all.status_code == 200
    trades_all = resp_all.json()["trades"]
    for t in trades_all[:10]:
        assert "universe" in t, "Trade must be tagged with universe"
        assert t["universe"] in ("CRYPTO", "SPORTS", "INVESTMENTS")

    # 2. Sports trades
    resp_sports = client.get("/api/admin/trades?universe=SPORTS&limit=50")
    assert resp_sports.status_code == 200
    sports_trades = resp_sports.json()["trades"]
    for t in sports_trades:
        assert t["universe"] == "SPORTS"

    # 3. Crypto trades
    resp_crypto = client.get("/api/admin/trades?universe=CRYPTO&limit=50")
    assert resp_crypto.status_code == 200
    crypto_trades = resp_crypto.json()["trades"]
    for t in crypto_trades:
        assert t["universe"] == "CRYPTO"


def test_admin_shadow_income_and_ladder_config_update():
    """Verify that admin can update Shadow Income (Daily Singles) settings via /api/admin/users/{user_id}/config."""
    from backend.sports_engine.singles_manager import DailySinglesManager

    # Update User 2 Shadow Income config
    resp = client.post(
        "/api/admin/users/2/config",
        json={
            "shadow_income_enabled": True,
            "shadow_income_sizing_mode": "FIXED",
            "shadow_income_fixed_size": 25.0,
            "shadow_income_risk_pct": 3.0,
            "shadow_income_max_daily_trades": 8,
            "shadow_income_min_confidence": 75.0,
            "shadow_income_min_edge": 3.5,
            "sports_max_wager": 20.0
        }
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["success"] is True

    # Verify directly via DailySinglesManager
    cfg = DailySinglesManager.get_config(2)
    assert cfg["is_enabled"] == 1
    assert cfg["sizing_mode"] == "FIXED"
    assert cfg["fixed_trade_size"] == 25.0
    assert cfg["max_daily_trades"] == 8
    assert cfg["min_confidence"] == 75.0
    assert cfg["min_edge"] == 3.5

    # Verify reflected in list_all_users
    users_resp = client.get("/api/admin/users")
    u2 = next((u for u in users_resp.json()["users"] if u["id"] == 2), None)
    assert u2 is not None
    assert u2["shadow_income_enabled"] is True
    assert u2["shadow_income_sizing_mode"] == "FIXED"
    assert u2["shadow_income_fixed_size"] == 25.0
    assert u2["singles_config"]["fixed_trade_size"] == 25.0


def test_admin_unauthorized_access(monkeypatch):
    """Verify security: remote unauthenticated requests to ladder endpoints are rejected with 401."""
    monkeypatch.delenv("APP_API_TOKEN", raising=False)
    app.dependency_overrides.pop(require_admin_auth, None)
    unauth_client = TestClient(app)
    unauth_client.cookies.clear()
    # Provide remote proxy header so local loopback bypass is denied
    resp = unauth_client.get("/api/admin/users/2/ladder", headers={"x-forwarded-for": "198.51.100.25"})
    assert resp.status_code == 401
