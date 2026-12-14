"""Unit tests for backend.btc.qwen_cloud_gate."""

from unittest.mock import MagicMock, patch

from backend.btc.qwen_cloud_gate import call_qwen_cloud_gate


def _sample_dossier(asset: str = "BTC") -> dict:
    return {
        "contract": {
            "asset": asset,
            "ticker": "KXBTC15M-TEST",
            "strike_price": 84000.0,
            "current_spot_price": 84120.0,
            "yes_ask": 0.56,
            "yes_bid": 0.55,
        }
    }


def test_qwen_disabled_returns_none(monkeypatch):
    monkeypatch.delenv("QWEN_CLOUD_GATE_ENABLED", raising=False)
    assert call_qwen_cloud_gate(_sample_dossier()) is None


def test_qwen_executes_when_above_min_confidence(monkeypatch):
    monkeypatch.setenv("QWEN_CLOUD_GATE_ENABLED", "1")
    monkeypatch.setenv("QWEN_CLOUD_MIN_CONFIDENCE", "70")

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "message": {
            "content": '{"decision":"EXECUTE","direction":"YES","confidence":78,"reason":"Positive-EV setup."}'
        }
    }
    with patch("backend.btc.qwen_cloud_gate.requests.post", return_value=mock_resp):
        res = call_qwen_cloud_gate(_sample_dossier(), allow_pass=True)

    assert res is not None
    assert res["decision"] == "EXECUTE"
    assert res["direction"] == "YES"
    assert res["confidence"] == 78.0
    assert res["model"] == "qwen2.5:32b"


def test_qwen_low_confidence_becomes_pass(monkeypatch):
    monkeypatch.setenv("QWEN_CLOUD_GATE_ENABLED", "1")
    monkeypatch.setenv("QWEN_CLOUD_MIN_CONFIDENCE", "70")

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "message": {
            "content": '{"decision":"EXECUTE","direction":"NO","confidence":62,"reason":"Borderline setup."}'
        }
    }
    with patch("backend.btc.qwen_cloud_gate.requests.post", return_value=mock_resp):
        res = call_qwen_cloud_gate(_sample_dossier(), allow_pass=True)

    assert res is not None
    assert res["decision"] == "PASS"
    assert res["direction"] == "PASS"


def test_qwen_low_confidence_honors_pass_even_in_no_pass_mode(monkeypatch):
    monkeypatch.setenv("QWEN_CLOUD_GATE_ENABLED", "1")
    monkeypatch.setenv("QWEN_CLOUD_MIN_CONFIDENCE", "70")

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "message": {
            "content": '{"decision":"EXECUTE","direction":"NO","confidence":58,"reason":"Borderline setup."}'
        }
    }
    with patch("backend.btc.qwen_cloud_gate.requests.post", return_value=mock_resp):
        res = call_qwen_cloud_gate(_sample_dossier(), allow_pass=False)

    assert res is not None
    assert res["decision"] == "PASS"
    assert res["direction"] == "PASS"


def test_qwen_ev_gate_executes_positive_ev_and_skips_overpriced(monkeypatch):
    monkeypatch.setenv("QWEN_CLOUD_GATE_ENABLED", "1")
    monkeypatch.setenv("QWEN_CLOUD_MIN_CONFIDENCE", "70")

    # 64% on NO when yes_bid=0.55 => no_ask=0.45, fee=0.02, edge=+0.17 >= 0.05 -> EXECUTE
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "message": {
            "content": '{"decision":"PASS","direction":"NO","confidence":64,"reason":"Positive-EV NO setup at 45c."}'
        }
    }
    with patch("backend.btc.qwen_cloud_gate.requests.post", return_value=mock_resp):
        res_ev = call_qwen_cloud_gate(_sample_dossier(), allow_pass=False)
    assert res_ev is not None
    assert res_ev["decision"] == "EXECUTE"
    assert res_ev["direction"] == "NO"

    # 64% on YES when yes_ask=0.70, fee=0.02, edge=-0.08 < 0.05 -> PASS
    overpriced = _sample_dossier()
    overpriced["contract"]["yes_ask"] = 0.70
    overpriced["contract"]["yes_bid"] = 0.69
    mock_resp.json.return_value = {
        "message": {
            "content": '{"decision":"EXECUTE","direction":"YES","confidence":64,"reason":"Overpriced YES."}'
        }
    }
    with patch("backend.btc.qwen_cloud_gate.requests.post", return_value=mock_resp):
        res_pass = call_qwen_cloud_gate(overpriced, allow_pass=False)
    assert res_pass is not None
    assert res_pass["decision"] == "PASS"
    assert res_pass["direction"] == "PASS"


def test_qwen_timeout_falls_back_to_none(monkeypatch):
    monkeypatch.setenv("QWEN_CLOUD_GATE_ENABLED", "1")
    with patch("backend.btc.qwen_cloud_gate.requests.post", side_effect=TimeoutError("timed out")):
        assert call_qwen_cloud_gate(_sample_dossier(), allow_pass=True) is None


def test_qwen_reads_kalshi_orderbook_prices():
    from backend.btc.qwen_cloud_gate import build_qwen_prompt_from_dossier

    dossier = {
        "contract": {
            "asset": "ETH",
            "ticker": "KXETH15M-TEST-OB",
            "strike_price": 2100.0,
            "current_spot_price": 2108.0,
            "seconds_elapsed_in_15m_candle": 120.0,
        },
        "kalshi_orderbook": {
            "yes_ask": 0.64,
            "yes_bid": 0.62,
            "no_ask": 0.38,
        },
    }
    prompt, yes_ask, no_ask = build_qwen_prompt_from_dossier(dossier)
    assert yes_ask == 0.64
    assert no_ask == 0.38
    assert "YES ask=0.64" in prompt
    assert "0.500 ->" in prompt
