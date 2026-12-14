# BRIEFING — 2026-10-26T21:53:00Z

## Mission
Implement Milestone M2: Gemini Intelligence Dossier & Telemetry Optimization (R2) — fixing NameError c_ema9/c_ema21, zero-VWAP distortion & NaNs, multi-timeframe ROC, bb_pct_b, MicrostructureEngine & 7-factor confluence integration, and 195s cache TTL.

## 🔒 My Identity
- Archetype: teamwork_preview_worker
- Roles: implementer, qa, specialist
- Working directory: C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\teamwork_preview_worker_m2
- Original parent: adba34c3-d35b-434f-8880-c56c987d9985
- Milestone: M2 (Gemini Telemetry & Dossier Optimization - R2)

## 🔒 Key Constraints
- DO NOT CHEAT. All implementations must be genuine.
- DO NOT hardcode test results, expected outputs, or verification strings in source code.
- Minimal change principle: surgical modifications, preserve comments and unrelated logic.
- Ensure strict RFC 8259 compliance (zero NaNs or Infs in JSON serialization).
- Run all regression tests before concluding.
- Write handoff.md and send completion message to orchestrator_12 (adba34c3-d35b-434f-8880-c56c987d9985).

## Current Parent
- Conversation ID: adba34c3-d35b-434f-8880-c56c987d9985
- Updated: 2026-10-26T21:53:00Z

## Task Summary
- **What to build**:
  1. Fix NameError `c_ema9` and `c_ema21` in `gemini_15m_gate.py` with defensive extraction and spot fallbacks.
  2. Fix zero-VWAP distortion and eliminate all NaN values in `gemini_15m_gate.py` and `exhaustion_detector.py`.
  3. Compute `bb_pct_b` and multi-timeframe ROC (`roc_1m`, `roc_5m`, `roc_15m`, `roc_1h`, `roc_4h`) in `indicators.py`, and expose in `extract_indicator_summary()`.
  4. Integrate `compute_directional_confluence_score()` and `MicrostructureEngine` into `_build_intelligence_dossier()` and Gemini prompt directives.
  5. Fix call budget fallback TTL to 195.0s in `gemini_15m_gate.py` (fixing `tests/test_gemini_call_budget.py`).
  6. Create `tests/test_gemini_telemetry_dossier.py` verifying complete non-null RFC 8259 telemetry and all M2 acceptance criteria.
  7. Run regression test suites.
- **Success criteria**: All tests pass cleanly, zero NameErrors, zero NaNs in telemetry JSON, 6/6 call budget tests pass, 10/10 dossier tests pass, 66/66 total regression tests pass.
- **Interface contracts**: `PROJECT.md`, `ORIGINAL_REQUEST.md`, `DISPATCH.md`
- **Code layout**: `PROJECT.md`

## Key Decisions Made
- Replaced 25s fallback model cache eviction with `FALLBACK_DECISION_TTL = 195.0` in pass mode and `MAX_DECISION_AGE_SEC = 900.0` in force mode to prevent evicting pre-fetched decisions before execution at T+65s.
- Defensive fallback in `compute_vwap` to `df["close"]` when cumulative volume is 0 or all zeros to guarantee `price_vs_vwap == 0.0`.
- Wrapped entire dossier in recursive `sanitize_telemetry_payload()` to convert any unexpected float NaN/Inf to 0.0, strictly complying with RFC 8259.
- Used real `MicrostructureEngine(symbol="BTC")` live snapshot and orderbook wall detector, safely falling back to balanced synthetic depth if the engine is uninitialized.
- Integrated `compute_directional_confluence_score` as a quantitative signal and tiebreaker in every-interval forced execution (`|score| >= 2.0`).

## Artifact Index
- `backend/btc/gemini_15m_gate.py` — Gemini 15m decision gate, dossier builder, prompt, cache TTL
- `backend/btc/indicators.py` — Technical indicators, ROC, Bollinger %b, VWAP
- `backend/btc/exhaustion_detector.py` — Safe VWAP sigma calculation
- `backend/btc/stale_quote_sniper.py` — Fixed fallback recommended_side to "NONE"
- `tests/test_gemini_telemetry_dossier.py` — Comprehensive unit test harness for M2 (10 tests)
- `tests/test_gemini_call_budget.py` — Call budget and cache TTL verification (6 tests)
- `handoff.md` — Final 5-component handoff report

## Change Tracker
- **Files modified**:
  - `backend/btc/indicators.py`: Added `compute_roc()`, `bb_pct_b`, `roc_1m/5m/15m/1h/4h`, safe min_periods=1, zero-volume VWAP fallback to close.
  - `backend/btc/exhaustion_detector.py`: Added NaN/Inf guards and zero-VWAP protection.
  - `backend/btc/stale_quote_sniper.py`: Replaced `None` with `"NONE"` in default recommended_side.
  - `backend/btc/gemini_15m_gate.py`: Fixed `c_ema9`/`c_ema21` NameError, 195.0s fallback TTL, safe vwap dev, MicrostructureEngine & confluence integration, RFC 8259 sanitation.
  - `tests/test_gemini_call_budget.py`: Added 3 tests validating fallback retention and TTL.
  - `tests/test_gemini_telemetry_dossier.py`: Created 10 test cases covering all M2 criteria.
- **Build status**: PASS (66/66 regression tests passing)
- **Pending issues**: None

## Quality Status
- **Build/test result**: PASS (66 passed, 0 failed, 1 deprecation warning)
- **Lint status**: Clean
- **Tests added/modified**: `tests/test_gemini_telemetry_dossier.py` (+10 tests), `tests/test_gemini_call_budget.py` (+3 tests)

## Loaded Skills
- None
