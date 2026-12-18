"""
Regression tests for audit fix #5 (2026-12-18): saas_broadcaster.py must not hide errors.

The broadcaster used to have 15 `except Exception: pass` blocks. Among them: a pre-trade
LIVE balance check that silently vanished on error, loss/CVD vetoes that silently stopped
applying, and fill push notifications that failed invisibly. Each now reports through a
rate-limited `_log_swallowed()` helper. These tests read the source with `ast` (no app
boot, no imports of the heavy module) so they stay fast and side-effect free.
"""
import ast
import os

BROADCASTER = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "btc", "auto_executor", "saas_broadcaster.py",
)


def _tree():
    with open(BROADCASTER, "r", encoding="utf-8") as f:
        return ast.parse(f.read())


def _is_broad(handler):
    return handler.type is None or (
        isinstance(handler.type, ast.Name) and handler.type.id in ("Exception", "BaseException")
    )


def _is_silent(handler):
    return all(isinstance(b, (ast.Pass, ast.Continue)) for b in handler.body)


def _enclosing_function(tree, lineno):
    best = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.lineno <= lineno <= node.end_lineno and (best is None or node.lineno > best.lineno):
                best = node
    return best.name if best else "<module>"


def test_no_new_silent_broad_exception_handlers():
    """Only two silent handlers are intentional: the one inside _log_swallowed itself
    (reporting must never crash a trade) and releasing a lock that may not be held. Any
    other `except Exception: pass` hides a failure and must use _log_swallowed instead."""
    tree = _tree()
    allowed = {"_log_swallowed"}
    offenders = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Try):
            continue
        protects_lock_release = (
            len(node.body) == 1 and "_saas_eval_lock.release()" in ast.unparse(node.body[0])
        )
        for h in node.handlers:
            if _is_broad(h) and _is_silent(h) and not protects_lock_release:
                fn = _enclosing_function(tree, h.lineno)
                if fn not in allowed:
                    offenders.append(f"line {h.lineno} in {fn}()")
    assert not offenders, (
        "silent `except Exception: pass` found in saas_broadcaster.py -- use "
        "_log_swallowed(key, err) instead: " + ", ".join(offenders)
    )


def test_safety_critical_handlers_report_at_warning():
    """The handlers that hid real risk must report at warning level, not debug."""
    src = open(BROADCASTER, "r", encoding="utf-8").read()
    for key in ("pre_trade_live_balance_check", "fill_push_notification",
                "loss_veto_1h_exhaustion", "loss_veto_wick_depth",
                "cvd_divergence_veto_a", "cvd_divergence_veto_b"):
        assert f'_log_swallowed("{key}", _swallowed_e, "warning")' in src, f"{key} must log at warning"


def _load_helper():
    """Exec only the _log_swallowed helper with a recording logger stub."""
    tree = _tree()
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_log_swallowed")
    calls = []

    class _Logger:
        def warning(self, msg):
            calls.append(("warning", msg))

        def debug(self, msg):
            calls.append(("debug", msg))

    ns = {"logger": _Logger(), "_SWALLOWED_LAST": {}}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), BROADCASTER, "exec"), ns)
    return ns["_log_swallowed"], calls


def test_log_swallowed_reports_once_per_key_per_window():
    log_swallowed, calls = _load_helper()
    err = RuntimeError("balance API timeout")

    log_swallowed("pre_trade_live_balance_check", err, "warning")
    log_swallowed("pre_trade_live_balance_check", err, "warning")  # inside 5-minute window

    assert len(calls) == 1, "a repeating error must not flood the log"
    level, msg = calls[0]
    assert level == "warning"
    assert "pre_trade_live_balance_check" in msg and "RuntimeError" in msg and "balance API timeout" in msg


def test_log_swallowed_keys_are_independent():
    log_swallowed, calls = _load_helper()
    log_swallowed("fill_push_notification", ValueError("x"), "warning")
    log_swallowed("cvd_divergence_veto_a", ValueError("y"), "warning")
    assert len(calls) == 2, "different handlers must each get reported"


def test_log_swallowed_never_raises():
    """Reporting runs inside exception handlers on the trade path, so it must never throw,
    even if the logger itself is broken."""
    tree = _tree()
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_log_swallowed")

    class _BrokenLogger:
        def warning(self, msg):
            raise OSError("log disk full")

    ns = {"logger": _BrokenLogger(), "_SWALLOWED_LAST": {}}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), BROADCASTER, "exec"), ns)
    ns["_log_swallowed"]("pre_trade_live_balance_check", RuntimeError("z"), "warning")  # must not raise
