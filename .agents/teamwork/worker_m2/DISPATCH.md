# Dispatch for Worker M2: Execution Engine, Settlement & TP/SL Restoration

## Identity & Role
- Agent: teamwork_worker
- Role: Execution & Settlement Systems Engineer
- Working directory: C:/Users/Vill3/Desktop/kalshi-ai-trader/.agents/teamwork/worker_m2

## Context & Inputs
- Path to ORIGINAL_REQUEST.md: C:/Users/Vill3/Desktop/kalshi-ai-trader/.agents/teamwork/ORIGINAL_REQUEST.md (MANDATORY: Read before starting)
- Project Root: C:/Users/Vill3/Desktop/kalshi-ai-trader
- Reference Survey Reports:
  - C:/Users/Vill3/Desktop/kalshi-ai-trader/.agents/teamwork/explorer_survey_1/handoff.md
  - C:/Users/Vill3/Desktop/kalshi-ai-trader/.agents/teamwork/explorer_survey_2/handoff.md

## Write Ownership Boundaries
You exclusively own and may edit these files:
- `backend/saas_settler.py`
- `backend/btc/auto_executor/remediations.py`
- `backend/btc/auto_executor/stop_manager.py`
- `backend/btc/tpsl_optimizer.py`

## Mandatory Integrity Warning
DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A teamwork_auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.

## Detailed Tasks
1. **Restore Full AI Dynamic Exits & Unblock Take-Profit**:
   - In `backend/saas_settler.py` (around lines 1336–1355): ensure user take-profit (`tp_enabled`) is NEVER bypassed by `ai_exits_active`. If `ai_exits_active` is enabled, run AI dynamic exits, but also respect user-configured `take_profit_pct` and `stop_loss_pct` when breached.
   - In `backend/btc/auto_executor/remediations.py` (around line 355): restore the full AI dynamic exit rules:
     * Deep ITM protection / run to settlement if conviction holds
     * Peak profit ratchet (e.g. +50% gain giving back 4¢, +25% giving back 6¢, +15% giving back to +1¢)
     * Guaranteed breakeven lock
     * Structural spot invalidation
     * Late-interval profit lock
     Ensure all 5 tests in `tests/test_ai_dynamic_exits.py`, `tests/test_settler_multi_asset.py`, and `tests/test_stop_loss_reliability.py` pass.

2. **Fix Partial Exit Position Wiping**:
   - In `backend/btc/auto_executor/stop_manager.py` (lines 48–88, 112):
     Fix `remaining_count`. When closing a partial position (e.g. closing 5 out of 10 contracts), `remaining_count` must be computed relative to `initial_count` (`initial_count - filled_count`), NOT `count - filled_count`. Only close the entire trade if `remaining_count <= 0`. Otherwise, keep `trade["count"] = remaining_count`, update `trade["cost"]`, and keep `trade["status"] = "OPEN"`.

3. **Fix Mathematical Inversion of Gain/Loss on NO Contracts**:
   - In `backend/btc/tpsl_optimizer.py` (lines 65–71):
     When holding a NO contract bought at `entry`, settling or exiting at `exit_p` yields:
     `gain_pct = (exit_p - entry) / entry * 100.0`
     `loss_pct = (entry - exit_p) / entry * 100.0`
     Do NOT invert the formula for NO contracts (a buyer of NO profits when `exit_p > entry` and loses when `exit_p < entry`).

4. **Prevent Retroactive Stop-Loss Fabricating Live Fills**:
   - In `backend/saas_settler.py` (lines 1051–1061):
     Wrap retroactive stop-loss logic with `if t.get("trade_mode") == "PAPER":`. Never alter `exit_price` on LIVE trades that expired worthless.

5. **Eliminate 1.5s Spin-Lock Settler Churn**:
   - In `backend/saas_settler.py` (lines 458–471):
     Align `fast_exit_check()` with `evaluate_ai_dynamic_exits()` conditions so that `fast_exit_check` does not continuously flag exits that `evaluate_ai_dynamic_exits` rejects.

6. **Verification & Tests**:
   Run tests via `run_command`:
   - `python -m pytest tests/test_settler_multi_asset.py -v`
   - `python -m pytest tests/test_stop_loss_reliability.py -v`
   - `python -m pytest tests/test_ai_dynamic_exits.py -v`
   - `python -m pytest tests/test_spike_dip_scalper.py -v`
   - `python -m pytest tests/test_adversarial_m1_gate.py -v`
   Document all commands and passing outputs in `handoff.md`.


## 2026-11-09T18:13:36Z
[Message] timestamp=2026-11-09T18:13:36Z sender=288c4cc8-9ac2-4aa9-8406-9cfa725218aa priority=MESSAGE_PRIORITY_HIGH content=You are Worker M2 (teamwork_worker) in the crypto universe audit and remediation.
Your working directory is: C:/Users/Vill3/Desktop/kalshi-ai-trader/.agents/teamwork/worker_m2
Read your instructions in: C:/Users/Vill3/Desktop/kalshi-ai-trader/.agents/teamwork/worker_m2/DISPATCH.md
MANDATORY: Read C:/Users/Vill3/Desktop/kalshi-ai-trader/.agents/teamwork/ORIGINAL_REQUEST.md before starting.

DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A teamwork_auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.

Scope: Implement fixes for Milestone M2 (Execution Engine, Settlement & TP/SL Restoration):
1. In backend/saas_settler.py and backend/btc/auto_executor/remediations.py, unblock user take-profit and restore full AI dynamic exit logic (ratchet, breakeven, spot invalidation, late-interval lock) so tests in test_settler_multi_asset.py, test_stop_loss_reliability.py, and test_ai_dynamic_exits.py pass.
2. In backend/btc/auto_executor/stop_manager.py, fix partial exit bug so remaining contracts are not wiped.
3. In backend/btc/tpsl_optimizer.py, fix inverted gain/loss on NO contracts.
4. In backend/saas_settler.py, restrict retroactive stop-loss to PAPER mode only.
5. In backend/saas_settler.py, resolve 1.5s spin-lock churn between fast_exit_check and settler pass.
6. Run test verification and document passing results in handoff.md in your working directory.
Notify the orchestrator via send_message when complete.
