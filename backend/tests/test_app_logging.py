"""
Tests for backend/core/app_logging.py (audit 2026-12-18): every process must persist its
logs to its own file regardless of how it was launched, and a failed rotation (Windows
file locks) must not break logging.
"""
import importlib.util
import logging
import os
import sys

import pytest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def app_logging():
    path = os.path.join(BACKEND_DIR, "core", "app_logging.py")
    spec = importlib.util.spec_from_file_location("app_logging_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def clean_root():
    root = logging.getLogger()
    before_handlers, before_level = list(root.handlers), root.level
    yield root
    for h in list(root.handlers):
        if h not in before_handlers:
            root.removeHandler(h)
            h.close()
    root.setLevel(before_level)


def _flush(root):
    for h in root.handlers:
        h.flush()


def test_module_loggers_reach_the_file(app_logging, clean_root, tmp_path):
    """The core bug: messages from module loggers (e.g. the broadcaster) never reached a
    file. Anything logged under any logger name in this process must land in the file."""
    path = app_logging.install_file_logging("worker_app", log_dir=str(tmp_path))
    logging.getLogger("backend.btc.auto_executor.saas_broadcaster").warning(
        "[SaaS Broadcast] swallowed error in pre_trade_live_balance_check: RuntimeError: x")
    logging.getLogger("backend.btc.edge_model").info("[EntryRules] UNSANCTIONED edit reverted")
    _flush(clean_root)
    text = open(path, encoding="utf-8").read()
    assert "pre_trade_live_balance_check" in text
    assert "UNSANCTIONED edit reverted" in text, "INFO-level module logs must be kept too"


def test_install_is_idempotent(app_logging, clean_root, tmp_path):
    app_logging.install_file_logging("server", log_dir=str(tmp_path))
    app_logging.install_file_logging("server", log_dir=str(tmp_path))
    logging.getLogger("x").warning("once")
    _flush(clean_root)
    text = open(os.path.join(tmp_path, "server.log"), encoding="utf-8").read()
    assert text.count("once") == 1, "a second call must not add a duplicate handler"


def test_rotation_happens_at_size_cap(app_logging, clean_root, tmp_path):
    path = app_logging.install_file_logging("server", log_dir=str(tmp_path), max_bytes=2000, backup_count=2)
    for i in range(200):
        logging.getLogger("x").warning("line %d %s", i, "y" * 40)
    _flush(clean_root)
    assert os.path.exists(path + ".1"), "the log must rotate once it passes max_bytes"
    assert os.path.getsize(path) < 4000


def test_failed_rotation_keeps_logging(app_logging, clean_root, tmp_path, monkeypatch):
    """Windows refuses to rename a log file another process holds open. That used to leave
    the 5 MB cap unenforced (server_watchdog.log.2 reached 104 MB). A failed rollover must
    be skipped, and logging must carry on in the current file without raising."""
    path = app_logging.install_file_logging("server", log_dir=str(tmp_path), max_bytes=500, backup_count=2)

    def refuse(*a, **k):
        raise PermissionError("[WinError 32] The process cannot access the file")

    monkeypatch.setattr(app_logging.os, "rename", refuse, raising=False)
    import logging.handlers as lh
    monkeypatch.setattr(lh.os, "rename", refuse)
    monkeypatch.setattr(lh.os, "replace", refuse, raising=False)

    handler = next(h for h in clean_root.handlers if getattr(h, "baseFilename", "") == os.path.abspath(path))
    errors = []
    monkeypatch.setattr(handler, "handleError", lambda record: errors.append(record))

    for i in range(50):
        logging.getLogger("x").warning("after-lock %d %s", i, "z" * 30)
    _flush(clean_root)
    text = open(path, encoding="utf-8").read()
    # A plain RotatingFileHandler drops the record that triggered each failed rollover
    # (39 of 50 lost in testing) and prints a traceback for each one.
    assert not errors, f"{len(errors)} log records failed to write during a locked rotation"
    assert all(f"after-lock {i} " in text for i in range(50)), "no log line may be lost"


def test_never_raises_on_unwritable_dir(app_logging, clean_root, tmp_path):
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("file, not a folder")
    app_logging.install_file_logging("server", log_dir=str(blocker / "logs"))  # must not raise
