"""The Head Trader panel must find a decision made by another server process.

Decisions live in each process's _MASTER_CACHE. The dashboard endpoint falls back
to the file that _persist_latest_decision writes, so a second process still shows it.
"""
import json

import backend.btc.gemini_15m_gate as gate
import backend.routes.engine as engine


def test_decision_persisted_and_served_from_disk(tmp_path, monkeypatch):
    path = tmp_path / "gemini_latest_decisions.json"
    monkeypatch.setattr(gate, "LATEST_DECISION_PATH", str(path))
    monkeypatch.setattr(engine, "_dossier_trade_numbers", lambda *a, **k: {})
    monkeypatch.setattr(gate, "_MASTER_CACHE", {})

    res = {"direction": "YES", "confidence": 74.0, "reason": "test", "timestamp": 1.0,
           "panel": {"summary": "x"}}
    gate._persist_latest_decision("BTC", "KXBTC15M-TEST-15", res)

    body = json.loads(engine.api_gemini_live_dossier("btc").body)

    assert body["has_decision"] is True
    assert body["direction"] == "YES"
    assert body["confidence"] == 74.0


def test_no_file_reports_no_decision(tmp_path, monkeypatch):
    monkeypatch.setattr(gate, "LATEST_DECISION_PATH", str(tmp_path / "missing.json"))
    monkeypatch.setattr(gate, "_MASTER_CACHE", {})

    body = json.loads(engine.api_gemini_live_dossier("BTC").body)

    assert body["has_decision"] is False
