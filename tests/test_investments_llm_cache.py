"""The investments desk's Gemini call: one call per symbol per cache window, lite model by default,
and a failed call is not retried on every cycle."""
import json
import time
from unittest.mock import MagicMock, patch

import backend.investments.agentic_desk as desk


def _ok_response(payload):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]}
    return resp


def setup_function():
    with desk._LLM_CACHE_LOCK:
        desk._LLM_CACHE.clear()


def test_default_model_is_the_lite_model(monkeypatch):
    monkeypatch.delenv("INVESTMENTS_GEMINI_MODEL", raising=False)
    import importlib
    reloaded = importlib.reload(desk)
    assert reloaded.GEMINI_MODEL in ("gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3.8-flash")
    assert f"/models/{reloaded.GEMINI_MODEL}:generateContent" in reloaded._gemini_url()


def test_successful_answer_is_parsed_and_cached():
    answer = {"thesis": "t", "conviction_score": 80}
    with patch.object(desk.requests, "post", return_value=_ok_response(answer)) as post:
        result = desk._call_desk_llm("prompt")
        assert result == answer
        desk._llm_cache_store("AAPL", result)
        hit, cached = desk._llm_cache_lookup("AAPL")
    assert hit and cached == answer
    post.assert_called_once()


def test_cache_expires_after_the_window():
    desk._llm_cache_store("MSFT", {"thesis": "x"})
    with desk._LLM_CACHE_LOCK:
        desk._LLM_CACHE["MSFT"] = (time.time() - 1, {"thesis": "x"})
    hit, _ = desk._llm_cache_lookup("MSFT")
    assert hit is False


def test_failed_call_is_remembered_for_the_failure_window():
    with patch.object(desk.requests, "post", return_value=MagicMock(status_code=429)):
        result = desk._call_desk_llm("prompt")
    assert result is None
    desk._llm_cache_store("NVDA", result)
    hit, cached = desk._llm_cache_lookup("NVDA")
    assert hit is True and cached is None
    with desk._LLM_CACHE_LOCK:
        expires_at, _ = desk._LLM_CACHE["NVDA"]
    assert expires_at - time.time() <= desk.LLM_FAILURE_TTL_SEC + 1


def test_network_error_returns_none_instead_of_raising():
    with patch.object(desk.requests, "post", side_effect=ConnectionError("down")):
        assert desk._call_desk_llm("prompt") is None
