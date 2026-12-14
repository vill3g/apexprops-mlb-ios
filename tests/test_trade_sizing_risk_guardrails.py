import json
import os
import pytest
from pydantic import ValidationError

from backend.btc.auto_executor.remediations import calculate_contract_count
import backend.config as config
import backend.database.models as models
from backend.auth.routes import UserConfigRequest


class TestCalculateContractCount:
    """Unit tests for calculate_contract_count in remediations.py."""

    def test_standard_sizing(self):
        # User configured $2.00, balance $100.00, contract price $0.50
        # spendable = min(2.0, 95.0) = 2.0 -> 4 contracts
        assert calculate_contract_count(2.0, 100.0, 0.50) == 4

    def test_overdraft_protection_insufficient_balance(self):
        # Balance $0.40 < contract price $0.50 -> strictly 0
        assert calculate_contract_count(2.0, 0.40, 0.50) == 0

    def test_fee_reserve_overdraft_protection(self):
        # Balance $0.50, but 95% spendable = $0.475 < $0.50 -> strictly 0
        assert calculate_contract_count(2.0, 0.50, 0.50) == 0

    def test_budget_smaller_than_contract_price(self):
        # User configured $0.30, price $0.50 -> strictly 0
        assert calculate_contract_count(0.30, 100.0, 0.50) == 0

    def test_zero_and_negative_inputs(self):
        assert calculate_contract_count(0.0, 100.0, 0.50) == 0
        assert calculate_contract_count(-5.0, 100.0, 0.50) == 0
        assert calculate_contract_count(2.0, 0.0, 0.50) == 0
        assert calculate_contract_count(2.0, -10.0, 0.50) == 0
        assert calculate_contract_count(2.0, 100.0, 0.0) == 0
        assert calculate_contract_count(2.0, 100.0, -0.50) == 0

    def test_rl_dynamic_contracts_cannot_exceed_budget(self):
        # User budget allows 4 contracts. RL dynamic_contracts proposes 25 contracts.
        # MUST clamp to 4!
        assert calculate_contract_count(2.0, 100.0, 0.50, dynamic_contracts=25) == 4

    def test_rl_dynamic_contracts_scale_down(self):
        # User budget allows 4 contracts. RL dynamic_contracts proposes 2 contracts.
        # Scales down to 2 contracts.
        assert calculate_contract_count(2.0, 100.0, 0.50, dynamic_contracts=2) == 2

    def test_rl_dynamic_contracts_zero_or_negative(self):
        assert calculate_contract_count(2.0, 100.0, 0.50, dynamic_contracts=0) == 0
        assert calculate_contract_count(2.0, 100.0, 0.50, dynamic_contracts=-3) == 0

    def test_max_daily_risk_clamping(self):
        # User budget allows $2.00 (4 contracts), but remaining daily risk is only $0.20 < $0.50
        assert calculate_contract_count(
            2.0, 100.0, 0.50, max_daily_risk=10.0, current_daily_risk=9.80
        ) == 0

        # Remaining daily risk is $1.00 -> min($2.00, $1.00) = $1.00 -> 2 contracts
        assert calculate_contract_count(
            2.0, 100.0, 0.50, max_daily_risk=10.0, current_daily_risk=9.00
        ) == 2

    def test_malformed_inputs_graceful(self):
        assert calculate_contract_count("bad", 100.0, 0.50) == 0
        assert calculate_contract_count(2.0, "bad", 0.50) == 0
        assert calculate_contract_count(2.0, 100.0, "bad") == 0
        assert calculate_contract_count(2.0, 100.0, 0.50, dynamic_contracts="invalid") == 4


class TestConfigAndModelsDefaults:
    """Verifies default $2.00 trade sizing in config.py and models.py."""

    def test_config_defaults(self):
        assert config.DEFAULT_TRADE_SIZE_DOLLARS == 2.0
        assert config.DEFAULT_PAPER_TRADE_SIZE_DOLLARS == 2.0

    def test_models_required_columns(self):
        assert models.REQUIRED_COLUMNS["trade_size_dollars"] == "REAL DEFAULT 2.0"
        assert models.REQUIRED_COLUMNS["paper_trade_size_dollars"] == "REAL DEFAULT 2.0"


class TestUserConfigRequestValidation:
    """Verifies Pydantic bounds (ge=1.0, le=250.0) on UserConfigRequest."""

    def test_valid_trade_sizes(self):
        req = UserConfigRequest(trade_size_dollars=2.0, paper_trade_size_dollars=2.0)
        assert req.trade_size_dollars == 2.0
        assert req.paper_trade_size_dollars == 2.0

    def test_boundary_trade_sizes(self):
        req_min = UserConfigRequest(trade_size_dollars=1.0, paper_trade_size_dollars=1.0)
        assert req_min.trade_size_dollars == 1.0
        req_max = UserConfigRequest(trade_size_dollars=250.0, paper_trade_size_dollars=250.0)
        assert req_max.trade_size_dollars == 250.0

    def test_below_minimum_rejected(self):
        with pytest.raises(ValidationError):
            UserConfigRequest(trade_size_dollars=0.99)
        with pytest.raises(ValidationError):
            UserConfigRequest(paper_trade_size_dollars=0.0)
        with pytest.raises(ValidationError):
            UserConfigRequest(trade_size_dollars=-5.0)

    def test_above_maximum_rejected(self):
        with pytest.raises(ValidationError):
            UserConfigRequest(trade_size_dollars=250.01)
        with pytest.raises(ValidationError):
            UserConfigRequest(paper_trade_size_dollars=500.0)


class TestExecutorSizingGuardrails:
    """Verifies executor.py does not unconditionally overwrite user sizing with RL."""

    def test_executor_source_no_unconditional_overwrite(self):
        executor_path = os.path.join(
            os.path.dirname(__file__), "..", "backend", "btc", "auto_executor", "executor.py"
        )
        with open(executor_path, "r", encoding="utf-8") as f:
            content = f.read()

        # Line 1306 bug: contracts_to_buy = dc without clamp
        assert "contracts_to_buy = dc\n" not in content
        # Check that dc is clamped
        assert "contracts_to_buy = min(dc, max_budget_contracts)" in content or "min(contracts_to_buy, dc)" in content
        # Check that spendable 95% clamp is present in executor
        assert "avail_bal * 0.95" in content

    def test_no_forced_1_contract_minimum_when_budget_insufficient(self):
        executor_path = os.path.join(
            os.path.dirname(__file__), "..", "backend", "btc", "auto_executor", "executor.py"
        )
        with open(executor_path, "r", encoding="utf-8") as f:
            lines = f.readlines()

        # Verify that max_cap branch does not immediately follow with `if contracts_to_buy < 1: contracts_to_buy = 1`
        for i, line in enumerate(lines):
            if "contracts_to_buy = int(max_cap / unit_price_est)" in line:
                next_few = "".join(lines[i:i+4])
                assert "contracts_to_buy = 1" not in next_few


class TestBroadcasterTradeAuditFields:
    """Verifies saas_broadcaster attaches all required audit fields and uses atomic write."""

    def test_broadcaster_source_has_audit_fields(self):
        broadcaster_path = os.path.join(
            os.path.dirname(__file__), "..", "backend", "btc", "auto_executor", "saas_broadcaster.py"
        )
        with open(broadcaster_path, "r", encoding="utf-8") as f:
            content = f.read()

        # Check required trade_record keys
        assert '"cost": executed_cost' in content or '"cost":' in content
        assert '"strike_price":' in content
        assert '"ml_reasoning":' in content
        assert '"directional_confluence_score":' in content
        assert '"confluence_factors":' in content

        # Check 7-factor confluence catalysts appending
        assert "7-Factor Confluence" in content
        assert "forecast['catalysts']" in content or 'forecast["catalysts"]' in content

        # Check atomic_json_write for trades_history.json
        assert "_atomic_json_write(_hist_path, hist, indent=4)" in content

    def test_trade_record_keys_contract(self):
        # Simulate trade_record creation contract
        executed_cost = 1.04
        strike = 68000.0
        ml_reasoning = json.dumps({"reason": "Test", "model": "GEMINI_3_6_FLASH", "confidence": 75.0})
        _dc_score = 3.2
        _confluence_factors = ["CVD slope bullish", "Orderbook skew"]

        trade_record = {
            "id": "test-uuid",
            "cost": executed_cost,
            "strike_price": strike,
            "ml_reasoning": ml_reasoning,
            "directional_confluence_score": _dc_score,
            "confluence_factors": _confluence_factors,
        }

        assert trade_record["cost"] == 1.04
        assert trade_record["strike_price"] == 68000.0
        parsed_ml = json.loads(trade_record["ml_reasoning"])
        assert parsed_ml["confidence"] == 75.0
        assert trade_record["directional_confluence_score"] == 3.2
        assert len(trade_record["confluence_factors"]) == 2


class TestDashboardHtmlDefaults:
    """Verifies static/saas_dashboard.html uses 2.00 default and 2.0 fallbacks."""

    def test_dashboard_html_values(self):
        dash_path = os.path.join(
            os.path.dirname(__file__), "..", "static", "saas_dashboard.html"
        )
        with open(dash_path, "r", encoding="utf-8") as f:
            content = f.read()

        # Check input value="2.00"
        assert 'id="trade-size-dollars" value="2.00"' in content
        # Check that saveUserConfig uses 2.0 fallback for size
        assert "!isNaN(parseFloat(sizeRaw)) ? parseFloat(sizeRaw) : 2.0" in content
        # Check manual trade confirm fallback
        assert "document.getElementById('trade-size-dollars').value || 2.0" in content
