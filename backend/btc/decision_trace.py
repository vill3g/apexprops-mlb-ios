"""
Decision tracing for the crypto trade-decision function (audit 2026-12-18, architecture phase 1).

SaasBroadcasterMixin.evaluate_and_execute_saas_users contains a nested 4,750-line function,
_execute_single_user_trade, that makes every crypto trade decision through ~132 `return`
exits (each one a veto/gate or the trade itself). Before restructuring it, we need a record
of which exit real decisions take, so a refactored version can be checked against it.

How: Python 3.12's sys.monitoring, attached to that ONE code object only (PY_START and
PY_RETURN local events). The decision code is not modified at all. Overhead is a callback
per call/return of that single function; context is read from the frame only when the exit
changes, and records are written only on transitions, so the log stays small.

Output: backend/data/decision_trace/YYYY-MM-DD.jsonl, one record per (interval, user) run of
the same exit:
    {"interval", "user", "asset", "exit_line", "exit_src", "n", "first", "last", "sec_elapsed",
     "ctx": {side, direction, g_dir, conf, market_price, ...}, "src_sha": <file fingerprint>}
`n` is how many consecutive evaluations took that exit. Calls that raise instead of returning
are not recorded.

Known limit: CPython merges a few bare `return`s with a neighbouring exit. In the Dec 18 source,
122 of the function's 127 exits map to their own instruction; lines 2232, 2477, 4891, 4904 and
4910 are reported as a neighbouring exit's line.

Disable with DECISION_TRACE=0 in the environment. Any failure here disables tracing; it never
affects trading.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import linecache
import logging
import os
import sys
import threading
import time
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

TARGET_NAME = "_execute_single_user_trade"
OUT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "decision_trace")
CTX_KEYS = ("side", "direction", "g_dir", "conf", "g_conf", "g_model", "market_price", "contracts",
            "filled_price", "order_limit_price", "trade_id", "eff_style", "_shadow_side",
            "is_eit_family", "_is_decision_model", "risk_amount")
STALE_SECONDS = 120.0

_state: Dict[str, Any] = {"installed": False, "tool": None, "code": None, "src_sha": "",
                          "lines": {}, "snippets": {}, "runs": {}, "last_sweep": 0.0}
_lock = threading.Lock()
_tls = threading.local()


def _find_target_code(module) -> Optional[Any]:
    """Locate the nested function's code object (it is a constant of its parent's code)."""
    def walk(code):
        if code.co_name == TARGET_NAME:
            return code
        for c in code.co_consts:
            if hasattr(c, "co_consts"):
                found = walk(c)
                if found is not None:
                    return found
        return None

    for obj in vars(module).values():
        candidates = []
        if isinstance(obj, type):
            candidates = [v for v in vars(obj).values() if hasattr(v, "__code__")]
        elif hasattr(obj, "__code__"):
            candidates = [obj]
        for fn in candidates:
            found = walk(fn.__code__)
            if found is not None:
                return found
    return None


def _offset_to_line(code) -> Dict[int, int]:
    table = {}
    for start, end, line in code.co_lines():
        if line is None:
            continue
        for off in range(start, end, 2):
            table[off] = line
    return table


def _snippet(filename: str, line: int) -> str:
    """The return line plus the nearest preceding non-blank line, for a readable exit label."""
    here = linecache.getline(filename, line).strip()
    prev = ""
    for ln in range(line - 1, max(0, line - 6), -1):
        s = linecache.getline(filename, ln).strip()
        if s:
            prev = s
            break
    return (prev[:140] + " || " + here[:80]) if prev else here[:160]


def _scalar(v: Any) -> Any:
    if v is None or isinstance(v, (bool, int, float, str)):
        return v if not isinstance(v, str) else v[:80]
    return None


def _write(rec: Dict[str, Any]) -> None:
    try:
        os.makedirs(OUT_DIR, exist_ok=True)
        day = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d")
        with open(os.path.join(OUT_DIR, f"{day}.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str) + "\n")
    except Exception:
        pass


def _flush_run(key: str, run: Dict[str, Any]) -> None:
    rec = dict(run)
    rec["src_sha"] = _state["src_sha"]
    _write(rec)


def _sweep(now: float) -> None:
    """Write out runs whose (interval, user) has gone quiet, e.g. after the interval rolled."""
    stale = [k for k, r in _state["runs"].items() if now - r["last"] > STALE_SECONDS]
    for k in stale:
        _flush_run(k, _state["runs"].pop(k))


def _asset_from(interval: str) -> Optional[str]:
    """KXBTC15M-26DEC181015-15 -> BTC (fallback when `self` is not visible in the frame)."""
    head = str(interval or "").split("-", 1)[0].upper()
    if head.startswith("KX") and head.endswith("15M"):
        return head[2:-3] or None
    return None


def _on_start(code, offset):
    _tls.started = time.time()


def _record(exit_line: Any, frame) -> None:
    loc = frame.f_locals if frame is not None else {}
    user = loc.get("user") or {}
    selfobj = loc.get("self")
    interval = loc.get("current_interval_id") or ""
    uid = user.get("id") if isinstance(user, dict) else None
    key = f"{interval}|{uid}"
    now = time.time()
    with _lock:
        run = _state["runs"].get(key)
        if run is not None and run["exit_line"] == exit_line:
            run["n"] += 1
            run["last"] = now
        else:
            if run is not None:
                _flush_run(key, run)
            _state["runs"][key] = {
                "interval": interval, "user": uid,
                "asset": (getattr(selfobj, "asset", None) if selfobj is not None else None) or _asset_from(interval),
                "exit_line": exit_line,
                "exit_src": _state["snippets"].get(exit_line, "") if isinstance(exit_line, int) else exit_line,
                "n": 1, "first": now, "last": now,
                "sec_elapsed": _scalar(loc.get("sec_elapsed")),
                "ctx": {k: _scalar(loc.get(k)) for k in CTX_KEYS if _scalar(loc.get(k)) is not None},
            }
        if now - _state["last_sweep"] > 30.0:
            _state["last_sweep"] = now
            _sweep(now)


def _on_return(code, offset, retval):
    try:
        _record(_state["lines"].get(offset), sys._getframe(1))
    except Exception:
        pass


def install(module=None) -> bool:
    """Attach tracing to the decision function. Returns True if active. Never raises."""
    try:
        if _state["installed"]:
            return True
        if os.environ.get("DECISION_TRACE", "1").strip().lower() in ("0", "false", "no", "off"):
            return False
        mon = getattr(sys, "monitoring", None)
        if mon is None:
            logger.info("[DecisionTrace] sys.monitoring unavailable (needs Python 3.12+); tracing off")
            return False
        if module is None:
            from backend.btc.auto_executor import saas_broadcaster as module  # noqa: F811
        code = _find_target_code(module)
        if code is None:
            logger.warning(f"[DecisionTrace] {TARGET_NAME} not found; tracing off")
            return False
        tool = None
        for tid in (4, 3):
            try:
                mon.use_tool_id(tid, "decision_trace")
                tool = tid
                break
            except ValueError:
                continue
        if tool is None:
            logger.warning("[DecisionTrace] no free sys.monitoring tool id; tracing off")
            return False
        E = mon.events
        mon.register_callback(tool, E.PY_START, _on_start)
        mon.register_callback(tool, E.PY_RETURN, _on_return)
        mon.set_local_events(tool, code, E.PY_START | E.PY_RETURN)
        filename = code.co_filename
        try:
            with open(filename, "rb") as f:
                _state["src_sha"] = hashlib.sha1(f.read()).hexdigest()[:12]
        except OSError:
            pass
        _state["lines"] = _offset_to_line(code)
        _state["snippets"] = {ln: _snippet(filename, ln) for ln in set(_state["lines"].values())}
        _state.update(installed=True, tool=tool, code=code)
        logger.info(f"[DecisionTrace] tracing {TARGET_NAME} (tool {tool}) -> {OUT_DIR}")
        return True
    except Exception as e:
        logger.warning(f"[DecisionTrace] install failed, tracing off: {e}")
        return False


def uninstall() -> None:
    try:
        mon = sys.monitoring
        if _state["installed"]:
            mon.set_local_events(_state["tool"], _state["code"], 0)
            mon.register_callback(_state["tool"], mon.events.PY_START, None)
            mon.register_callback(_state["tool"], mon.events.PY_RETURN, None)
            mon.free_tool_id(_state["tool"])
        with _lock:
            for k in list(_state["runs"]):
                _flush_run(k, _state["runs"].pop(k))
        _state.update(installed=False, tool=None, code=None)
    except Exception:
        pass


def flush_all() -> None:
    with _lock:
        for k in list(_state["runs"]):
            _flush_run(k, _state["runs"].pop(k))
