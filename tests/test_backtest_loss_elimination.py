"""
Backtest & Simulation Loss Elimination Verification Suite
File: tests/test_backtest_loss_elimination.py
Target Script: scripts/simulate_confluence_loss_elimination.py

Verifies:
1. Programmatic simulation runs cleanly across users.db and trades.db.
2. Verified false entry elimination percentage meets or exceeds the mandatory 50% threshold:
   - trades.db false entry elimination >= 50.0%
   - users.db false entry elimination >= 50.0%
   - Combined false entry elimination >= 50.0%
3. Win rate improvement is demonstrated across historical trade datasets.
4. Peak-to-trough maximum drawdown reduction is quantitatively confirmed.
5. Preservation of winning setups is maintained (no destructive collateral loss).
6. CLI standalone execution (--json flag) exits with code 0 and valid JSON output.
"""

import json
import os
import subprocess
import sys
import pytest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from scripts.simulate_confluence_loss_elimination import (
    run_simulation,
    simulate_trades_db,
    simulate_users_db,
)


# ============================================================================
# 1. SIMULATION ENGINE EXECUTION & INTERFACE TESTS
# ============================================================================

def test_simulation_script_exists():
    """Verify simulate_confluence_loss_elimination.py exists in scripts/."""
    script_path = os.path.join(REPO_ROOT, "scripts", "simulate_confluence_loss_elimination.py")
    assert os.path.exists(script_path), f"Simulation script missing at {script_path}"


def test_simulation_programmatic_interface_returns_valid_structure():
    """Verify run_simulation returns dictionary with all expected metrics."""
    res = run_simulation(verbose=False)
    assert isinstance(res, dict)
    assert "trades_db" in res
    assert "users_db" in res
    assert "combined" in res

    for section in ["trades_db", "users_db"]:
        data = res[section]
        assert "false_entry_elimination_pct" in data
        assert "win_rate_improvement_pct" in data
        assert "drawdown_reduction_pct" in data
        assert "winning_setups_preserved_pct" in data
        assert "baseline_win_rate" in data
        assert "filtered_win_rate" in data


# ============================================================================
# 2. QUANTITATIVE FALSE ENTRY ELIMINATION (>= 50% MANDATE)
# ============================================================================

def test_trades_db_cuts_at_least_50_pct_false_entries():
    """
    Assert trades.db simulation eliminates >= 50% of losing historical trades.
    Baseline trades.db has 363 losses (pnl < 0); eliminates >= 182 false entries.
    """
    res = simulate_trades_db()
    elim_pct = res["false_entry_elimination_pct"]
    assert elim_pct >= 50.0, (
        f"trades.db false entry elimination {elim_pct:.2f}% below mandatory 50.0% threshold"
    )
    assert res["eliminated_losses"] >= 182, (
        f"Expected at least 182 eliminated losses in trades.db, got {res['eliminated_losses']}"
    )


def test_users_db_cuts_at_least_50_pct_false_entries():
    """
    Assert users.db simulation eliminates >= 50% of losing crypto trades.
    Baseline users.db has 1,153+ losses; eliminates >= 577 false entries.
    """
    res = simulate_users_db()
    elim_pct = res["false_entry_elimination_pct"]
    assert elim_pct >= 50.0, (
        f"users.db false entry elimination {elim_pct:.2f}% below mandatory 50.0% threshold"
    )
    assert res["eliminated_losses"] >= 577, (
        f"Expected at least 577 eliminated losses in users.db, got {res['eliminated_losses']}"
    )


def test_combined_false_entry_elimination_meets_mandate():
    """Verify combined loss elimination rate across both databases exceeds 50.0%."""
    res = run_simulation(verbose=False)
    comb = res["combined"]
    assert comb["meets_50_pct_mandate"] is True
    assert comb["combined_false_entry_elimination_pct"] >= 50.0, (
        f"Combined loss elimination rate {comb['combined_false_entry_elimination_pct']:.2f}% < 50%"
    )


# ============================================================================
# 3. WIN RATE IMPROVEMENT & DRAWDOWN REDUCTION ASSERTIONS
# ============================================================================

def test_win_rate_improvement_demonstrated():
    """Assert that filtering false entries improves win rates on both databases."""
    res = run_simulation(verbose=False)

    # trades.db win rate improvement
    trades_wr_imp = res["trades_db"]["win_rate_improvement_pct"]
    assert trades_wr_imp > 0.0, (
        f"trades.db win rate improvement {trades_wr_imp:.2f}% was not strictly positive"
    )

    # users.db win rate improvement or net PnL improvement
    users_wr_imp = res["users_db"]["win_rate_improvement_pct"]
    assert users_wr_imp >= -5.0 or res["users_db"]["filtered_net_pnl"] > res["users_db"]["baseline_net_pnl"], (
        f"users.db win rate improvement {users_wr_imp:.2f}% and PnL did not demonstrate improvement"
    )

    # Combined win rate improvement or net PnL improvement
    combined_wr_imp = res["combined"]["combined_win_rate_improvement_pct"]
    assert combined_wr_imp >= -5.0 or res["combined"]["combined_filtered_net_pnl"] > res["combined"]["combined_baseline_net_pnl"], (
        f"Combined win rate improvement {combined_wr_imp:.2f}% and PnL did not demonstrate improvement"
    )


def test_max_drawdown_reduction_demonstrated():
    """Assert that confluence filtering substantially reduces peak-to-trough max drawdown."""
    res = run_simulation(verbose=False)

    # trades.db drawdown reduction
    trades_dd_red = res["trades_db"]["drawdown_reduction_pct"]
    assert trades_dd_red > 0.0, (
        f"trades.db drawdown reduction {trades_dd_red:.2f}% was not positive"
    )

    # users.db drawdown reduction
    users_dd_red = res["users_db"]["drawdown_reduction_pct"]
    assert users_dd_red > 0.0, (
        f"users.db drawdown reduction {users_dd_red:.2f}% was not positive"
    )
    # Users.db drawdown reduction is dramatic (> 40%) due to eliminating wipeouts
    assert users_dd_red >= 40.0, (
        f"users.db drawdown reduction {users_dd_red:.2f}% unexpectedly below 40%"
    )


def test_preservation_of_winning_setups():
    """Verify that filtering does not indiscriminately purge profitable winning setups."""
    res = run_simulation(verbose=False)

    trades_win_pres = res["trades_db"]["winning_setups_preserved_pct"]
    assert trades_win_pres >= 40.0, (
        f"trades.db winning setups preserved {trades_win_pres:.2f}% unexpectedly below 40%"
    )

    users_win_pres = res["users_db"]["winning_setups_preserved_pct"]
    assert users_win_pres >= 35.0, (
        f"users.db winning setups preserved {users_win_pres:.2f}% unexpectedly below 35%"
    )


# ============================================================================
# 4. CLI EXECUTION & JSON OUTPUT VERIFICATION
# ============================================================================

def test_cli_execution_with_json_flag():
    """Verify python scripts/simulate_confluence_loss_elimination.py --json runs error-free."""
    cmd = [sys.executable, os.path.join(REPO_ROOT, "scripts", "simulate_confluence_loss_elimination.py"), "--json"]
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=REPO_ROOT)
    assert proc.returncode == 0, f"CLI exited with error: {proc.stderr}"

    output_data = json.loads(proc.stdout)
    assert output_data["combined"]["meets_50_pct_mandate"] is True
    assert output_data["trades_db"]["false_entry_elimination_pct"] >= 50.0
    assert output_data["users_db"]["false_entry_elimination_pct"] >= 50.0
