## 2026-10-26T22:51:33Z

You are teamwork_preview_worker_m3 (Milestone M3 Worker - Trade Sizing & Strict Risk Guardrails).
Your working directory is: C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\teamwork_preview_worker_m3.

MANDATORY FIRST STEP:
Read C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\ORIGINAL_REQUEST.md before taking any action.

MANDATORY INTEGRITY WARNING:
DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. An auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.

Write Ownership:
You exclusively own:
- backend/btc/auto_executor/remediations.py
- backend/btc/auto_executor/executor.py
- backend/btc/auto_executor/saas_broadcaster.py
- backend/config.py
- backend/database/models.py
- backend/auth/routes.py
- static/saas_dashboard.html
- tests/test_trade_sizing_risk_guardrails.py

Input Blueprint:
Read the 3 Explorer handoff reports and analyses:
- C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\teamwork_preview_explorer_m3_1\handoff.md
- C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\teamwork_preview_explorer_m3_2\handoff.md
- C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\teamwork_preview_explorer_m3_3\handoff.md

Your Tasks:
1. In backend/btc/auto_executor/remediations.py:
   - Implement calculate_contract_count(configured_size_dollars, avail_balance, contract_price, dynamic_contracts=None, max_daily_risk=None, current_daily_risk=0.0).
   - Invariant: spendable_budget = min(configured_size_dollars, avail_balance * 0.95).
   - If max_daily_risk is given: spendable_budget = min(spendable_budget, max(0.0, max_daily_risk - current_daily_risk)).
   - If avail_balance < contract_price or spendable_budget < contract_price: return 0 contracts (strictly NO trade / overdraft protection).
   - If balance allows: contracts = max(1, int(spendable_budget / contract_price)).
   - If dynamic_contracts is provided: contracts = min(contracts, int(dynamic_contracts)) (prevents RL model from ever exceeding user budget!).
2. In backend/btc/auto_executor/executor.py:
   - Remove line 1306 contracts_to_buy = dc unconditional overwrite!
   - Clamp contracts_to_buy to max_user_contracts = max(0, int(min(max_cap, avail_bal * 0.95) / unit_price_est)).
   - Remove hardcoded 1-contract minimums that force orders when balance or budget is insufficient.
3. In backend/config.py and backend/database/models.py:
   - Set DEFAULT_TRADE_SIZE_DOLLARS = 2.0 and DEFAULT_PAPER_TRADE_SIZE_DOLLARS = 2.0.
   - In models.py:144-145: Set "trade_size_dollars": "REAL DEFAULT 2.0" and "paper_trade_size_dollars": "REAL DEFAULT 2.0".
4. In backend/auth/routes.py:
   - Add Field(None, ge=1.0, le=250.0) validation to UserConfigRequest.
   - Align fallbacks from 5.0/50.0 to 2.0.
5. In backend/btc/auto_executor/saas_broadcaster.py:
   - Attach "cost", "strike_price", "ml_reasoning", "directional_confluence_score", and "confluence_factors" to trade_record (lines 2021-2052).
   - Always append 7-Factor Confluence factors to forecast["catalysts"].
   - Use atomic_json_write for trades_history.json.
6. In static/saas_dashboard.html:
   - Update input default value="2.00" and fallbacks to 2.0.
7. Create comprehensive test suite tests/test_trade_sizing_risk_guardrails.py and execute:
   - pytest tests/test_trade_sizing_risk_guardrails.py -v
   - Run full regression test suite across all crypto tests.

Document all implementations and test command outputs in handoff.md in your working directory, and call send_message to report completion.
