"""
Shared test fixtures for the crypto-universe safety-net tests (audit 2026-12-18).

These tests import the real production modules (kalshi_trader.py, edge_model.py,
gemini_decision_engine.py) directly off disk, without booting the FastAPI app or any
database. The only stub is backend.database.models.DATA_DIR, which edge_model.py reads
to find entry_rules.json; everything else is the module's real code.
"""
import importlib.util
import os
import sys
import types

import pytest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_module(rel_path: str, mod_name: str):
    path = os.path.join(BACKEND_DIR, rel_path)
    spec = importlib.util.spec_from_file_location(mod_name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """Stubs backend.database.models.DATA_DIR to an isolated tmp dir so edge_model.py
    never touches the real backend/data/entry_rules.json during tests."""
    pkg = types.ModuleType("backend")
    pkg.__path__ = []
    db_pkg = types.ModuleType("backend.database")
    db_pkg.__path__ = []
    models_mod = types.ModuleType("backend.database.models")
    models_mod.DATA_DIR = str(tmp_path)
    monkeypatch.setitem(sys.modules, "backend", pkg)
    monkeypatch.setitem(sys.modules, "backend.database", db_pkg)
    monkeypatch.setitem(sys.modules, "backend.database.models", models_mod)
    return str(tmp_path)


@pytest.fixture
def edge_model(data_dir):
    """Fresh edge_model module instance per test (module-level caches must not leak
    between tests)."""
    sys.modules.pop("edge_model_under_test", None)
    return _load_module("btc/edge_model.py", "edge_model_under_test")


@pytest.fixture
def kalshi_trader_module():
    sys.modules.pop("kalshi_trader_under_test", None)
    return _load_module("btc/kalshi_trader.py", "kalshi_trader_under_test")


@pytest.fixture
def gemini_decision_engine():
    sys.modules.pop("gemini_decision_engine_under_test", None)
    return _load_module("btc/gemini_decision_engine.py", "gemini_decision_engine_under_test")
