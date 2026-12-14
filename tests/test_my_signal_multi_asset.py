"""Tests for multi-asset resolution in /api/auth/my_signal route."""

import json
import time
from unittest.mock import patch

import pytest

import backend.auth.routes as routes
import backend.database.models as models


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    db_file = str(tmp_path / "my_signal_test.db")
    monkeypatch.setattr(models, "DB_PATH", db_file)
    monkeypatch.setattr(models, "DATA_DIR", str(tmp_path))
    models.init_db()
    yield tmp_path


def _create_user(target_asset: str = "BTC,ETH,SOL", pure_ai: int = 1) -> dict:
    uid = models.create_user("signal_user", "pw-hash")
    conn = models.get_db_connection()
    try:
        conn.execute(
            """
            UPDATE users
            SET trading_mode = 'LIVE',
                crypto_trading_mode = 'LIVE',
                paper_balance = 500.0,
                trade_size_dollars = 25.0,
                target_asset = ?,
                trading_style = 'AUTO',
                signal_source = 'RL_DQN',
                model_choice = 'shadow-ai',
                pure_ai_mode = ?,
                ai_enabled = 1
            WHERE id = ?
            """,
            (target_asset, pure_ai, uid),
        )
        conn.commit()
    finally:
        conn.close()
    return models.get_user_by_id(uid)


def test_my_signal_resolves_multi_asset_from_override(isolated_db, monkeypatch, tmp_path):
    user = _create_user(target_asset="BTC,ETH,SOL")
    override_file = tmp_path / "agent_signal_override.json"
    override_payload = {
        "ETH": {
            "direction": "YES",
            "confidence": 88.5,
            "reason": "Ethereum Breakout Momentum",
            "timestamp": time.time(),
            "ttl_seconds": 600.0,
            "ticker": "KXETH15M-TEST",
        }
    }
    override_file.write_text(json.dumps(override_payload), encoding="utf-8")

    monkeypatch.setattr("backend.btc.gemini_15m_gate._AGENT_OVERRIDE_PATH", str(override_file))

    with patch("backend.btc.kalshi_client.get_kalshi_15m_market", return_value={"ticker": "KXETH15M-TEST", "yes_ask": 0.52}):
        res = routes.get_my_signal(asset=None, current_user=user)

    assert res["success"] is True
    assert res["asset"] == "ETH"
    assert res["bias"] == "YES"
    assert res["action"] == "BUY_YES"
    assert res["prob_percent"] == 88.5
    assert "Shadow AI (ETH)" in res["status"]


def test_my_signal_explicit_query_param_asset(isolated_db, monkeypatch, tmp_path):
    user = _create_user(target_asset="BTC,ETH,SOL")
    override_file = tmp_path / "agent_signal_override.json"
    override_payload = {
        "BTC": {
            "direction": "PASS",
            "confidence": 50.0,
            "reason": "Chop",
            "timestamp": time.time(),
            "ttl_seconds": 600.0,
            "ticker": "KXBTC15M-TEST",
        },
        "SOL": {
            "direction": "NO",
            "confidence": 82.0,
            "reason": "Solana Exhaustion Dump",
            "timestamp": time.time(),
            "ttl_seconds": 600.0,
            "ticker": "KXSOL15M-TEST",
        },
    }
    override_file.write_text(json.dumps(override_payload), encoding="utf-8")

    monkeypatch.setattr("backend.btc.gemini_15m_gate._AGENT_OVERRIDE_PATH", str(override_file))

    with patch("backend.btc.kalshi_client.get_kalshi_15m_market", return_value={"ticker": "KXSOL15M-TEST", "no_ask": 0.45}):
        res = routes.get_my_signal(asset="SOL", current_user=user)

    assert res["success"] is True
    assert res["asset"] == "SOL"
    assert res["bias"] == "NO"
    assert res["action"] == "BUY_NO"
    assert res["prob_percent"] == 82.0
    assert "Shadow AI (SOL)" in res["status"]


def test_my_signal_snapshot_fallback_multi_asset(isolated_db, monkeypatch, tmp_path):
    user = _create_user(target_asset="ETH,SOL", pure_ai=0)
    user["model_choice"] = "RL_DQN"

    # No agent override
    monkeypatch.setattr("backend.btc.gemini_15m_gate._AGENT_OVERRIDE_PATH", str(tmp_path / "nonexistent.json"))

    snapshot_file = tmp_path / "signal_snapshot.json"
    snap_data = {
        "updated": time.time(),
        "results": {
            "ETH|AUTO|RL_DQN": {
                "ts": time.time(),
                "asset": "ETH",
                "ticker": "KXETH15M-SNAP",
                "strike": 1700.0,
                "sec_left": 400,
                "direction": "YES",
                "probability_percent": 74.0,
                "conviction_grade": "A",
                "catalysts": ["ETH Confluence"],
            }
        },
    }
    snapshot_file.write_text(json.dumps(snap_data), encoding="utf-8")
    monkeypatch.setattr("backend.btc.auto_executor.saas_broadcaster.SIGNAL_SNAPSHOT_PATH", str(snapshot_file))

    market_data = {
        "ticker": "KXETH15M-SNAP",
        "yes_ask": 0.58,
        "yes_bid": 0.56,
        "no_ask": 0.44,
        "no_bid": 0.42,
    }
    with patch("backend.btc.kalshi_client.get_kalshi_15m_market", return_value=market_data):
        res = routes.get_my_signal(asset=None, current_user=user)

    assert res["success"] is True
    assert res["asset"] == "ETH"
    assert res["bias"] == "YES"
    assert res["prob_percent"] == 74.0
    assert "buy YES" in res["status"]
