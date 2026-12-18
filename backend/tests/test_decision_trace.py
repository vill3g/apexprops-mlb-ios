"""
Tests for backend/btc/decision_trace.py (architecture phase 1). Uses a stand-in module shaped
like saas_broadcaster: a class method containing a nested _execute_single_user_trade that reads
closure variables and exits through several returns. Requires Python 3.12+ (sys.monitoring).
"""
import importlib.util
import json
import os
import sys
import types

import pytest

pytestmark = pytest.mark.skipif(not hasattr(sys, "monitoring"), reason="needs Python 3.12+")

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FAKE_SRC = '''
class SaasBroadcasterMixin:
    asset = "BTC"

    def evaluate_and_execute_saas_users(self, users, prices):
        current_interval_id = "KXBTC15M-TEST-00"
        sec_elapsed = 300
        out = []

        def _execute_single_user_trade(user, strike, _cycle_sec_left):
            side = "YES"
            asset = self.asset
            market_price = prices[user["id"]]
            if market_price > 0.68:
                return                      # veto: above corridor
            if market_price < 0.45:
                return                      # veto: below corridor
            out.append((user["id"], side, current_interval_id, sec_elapsed))
            return "placed"

        for u in users:
            _execute_single_user_trade(u, 100000.0, 600)
        return out
'''


@pytest.fixture
def tracer(tmp_path, monkeypatch):
    path = os.path.join(BACKEND_DIR, "btc", "decision_trace.py")
    spec = importlib.util.spec_from_file_location("decision_trace_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "OUT_DIR", str(tmp_path))
    yield mod
    mod.uninstall()


@pytest.fixture
def fake_module(tmp_path):
    f = tmp_path / "fake_broadcaster.py"
    f.write_text(FAKE_SRC)
    spec = importlib.util.spec_from_file_location("fake_broadcaster", str(f))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _records(tmp_path):
    out = []
    for name in os.listdir(tmp_path):
        if name.endswith(".jsonl"):
            out += [json.loads(l) for l in open(tmp_path / name, encoding="utf-8")]
    return out


def test_tracing_does_not_change_decisions(tracer, fake_module):
    users = [{"id": 1}, {"id": 2}, {"id": 3}]
    prices = {1: 0.55, 2: 0.80, 3: 0.30}
    before = fake_module.SaasBroadcasterMixin().evaluate_and_execute_saas_users(users, prices)
    assert tracer.install(fake_module) is True
    after = fake_module.SaasBroadcasterMixin().evaluate_and_execute_saas_users(users, prices)
    assert before == after == [(1, "YES", "KXBTC15M-TEST-00", 300)]


def test_records_which_exit_each_decision_took(tracer, fake_module, tmp_path):
    assert tracer.install(fake_module)
    users = [{"id": 1}, {"id": 2}, {"id": 3}]
    prices = {1: 0.55, 2: 0.80, 3: 0.30}
    fake_module.SaasBroadcasterMixin().evaluate_and_execute_saas_users(users, prices)
    tracer.flush_all()
    recs = {r["user"]: r for r in _records(tmp_path)}
    assert set(recs) == {1, 2, 3}
    assert "above corridor" in recs[2]["exit_src"]
    assert "below corridor" in recs[3]["exit_src"]
    assert 'return "placed"' in recs[1]["exit_src"]
    assert len({recs[u]["exit_line"] for u in recs}) == 3, "each exit must map to its own line"
    r = recs[1]
    assert r["interval"] == "KXBTC15M-TEST-00" and r["asset"] == "BTC" and r["sec_elapsed"] == 300
    assert r["ctx"]["side"] == "YES" and r["ctx"]["market_price"] == 0.55
    assert r["src_sha"], "records must carry a source fingerprint so line numbers stay meaningful"


def test_repeated_same_exit_is_one_record_with_a_count(tracer, fake_module, tmp_path):
    assert tracer.install(fake_module)
    obj = fake_module.SaasBroadcasterMixin()
    for _ in range(25):
        obj.evaluate_and_execute_saas_users([{"id": 9}], {9: 0.90})
    tracer.flush_all()
    recs = _records(tmp_path)
    assert len(recs) == 1 and recs[0]["n"] == 25, "the log must record transitions, not every cycle"


def test_exit_change_starts_a_new_record(tracer, fake_module, tmp_path):
    assert tracer.install(fake_module)
    obj = fake_module.SaasBroadcasterMixin()
    for p in (0.90, 0.90, 0.55, 0.55, 0.55):
        obj.evaluate_and_execute_saas_users([{"id": 5}], {5: p})
    tracer.flush_all()
    recs = _records(tmp_path)
    assert [r["n"] for r in recs] == [2, 3]


def test_asset_falls_back_to_ticker(tracer):
    assert tracer._asset_from("KXETH15M-26DEC181015-15") == "ETH"
    assert tracer._asset_from("KXBTC15M-X") == "BTC"
    assert tracer._asset_from("") is None


def test_disabled_by_env(tracer, fake_module, monkeypatch):
    monkeypatch.setenv("DECISION_TRACE", "0")
    assert tracer.install(fake_module) is False


def test_missing_target_is_harmless(tracer):
    empty = types.ModuleType("nothing_here")
    assert tracer.install(empty) is False


def test_finds_target_in_real_broadcaster_source():
    """The real file must still contain the function, nested where the tracer looks for it."""
    import ast
    src = open(os.path.join(BACKEND_DIR, "btc", "auto_executor", "saas_broadcaster.py"), encoding="utf-8").read()
    tree = ast.parse(src)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "SaasBroadcasterMixin")
    outer = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "evaluate_and_execute_saas_users")
    assert any(isinstance(n, ast.FunctionDef) and n.name == "_execute_single_user_trade" for n in ast.walk(outer))
