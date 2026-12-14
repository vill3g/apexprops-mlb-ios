# Dispatch Log — Worker M2: Gemini Telemetry & Dossier Optimization

**Timestamp**: 2026-10-26T21:35:00Z  
**From**: orchestrator_12 (`adba34c3-d35b-434f-8880-c56c987d9985`)  
**Mission**: Implement Milestone M2 (Gemini Intelligence Dossier & Telemetry Optimization - R2).  
**Original Request**: `C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\ORIGINAL_REQUEST.md`  
**Project Scope**: `C:\Users\Vill3\Desktop\kalshi-ai-trader\PROJECT.md`  
**Explorer Reports**:
- Explorer M2.1: `C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\teamwork_preview_explorer_m2_1\analysis_m2_1.md`
- Explorer M2.2: `C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\teamwork_preview_explorer_m2_2\analysis_m2_2.md`
- Explorer M2.3: `C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\teamwork_preview_explorer_m2_3\analysis_m2_3.md`

MANDATORY INTEGRITY WARNING:
DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A Forensic Auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.

Detailed Tasks for Worker M2:
1. `backend/btc/gemini_15m_gate.py`:
   - Fix `NameError: name 'c_ema9' is not defined` and `'c_ema21'` at lines ~1899, 1951 by defining them at line ~1755 with safe spot fallbacks.
   - Fix zero-VWAP deviation distortion at lines ~236–245: clamp `safe_vwap = close_val` when raw `vwap <= 0.0` or extreme distortion, yielding `price_vs_vwap = 0.0`. Apply `safe_float` to eliminate NaN values from JSON serialization.
   - Integrate `compute_directional_confluence_score()` from `backend.btc.analyzer.confluence` into `_build_intelligence_dossier()`.
   - Integrate `MicrostructureEngine.get_microstructure_snapshot(asset)` from `backend.engine.microstructure_engine` into `_build_intelligence_dossier()` under `"microstructure_orderbook_walls"` and `"spot_orderbook_microstructure_l2"`.
   - Extend fallback cache TTL to 195.0s in `_is_cached_decision_valid()` (fixing the 2 failures in `tests/test_gemini_call_budget.py`). Retain fallback models for 900.0s in Every-Interval force mode.
   - Fetch 15 1m candles (`limit=15`) in line ~945 to allow 5-minute ROC calculation.
2. `backend/btc/indicators.py`:
   - Calculate and store `bb_pct_b` in `add_all_indicators()`: `(close - bb_lower) / (bb_upper - bb_lower)`.
   - Implement `compute_roc(series, period)` and calculate `roc_1m`, `roc_5m`, `roc_15m`.
   - Expose `roc_15m`, `roc_1h`, `roc_4h`, `bb_pct_b`, `atr_percentile`, and candle microstructure in `extract_indicator_summary()`.
3. `backend/btc/exhaustion_detector.py`:
   - Guard VWAP sigma calculation against zero/empty VWAP.
4. Testing & Verification:
   - Create `tests/test_gemini_telemetry_dossier.py` to verify:
     - All 7 confluence factors present and non-null in dossier.
     - `MicrostructureEngine` orderbook walls and depth metrics present and non-null.
     - Multi-timeframe ROC (`roc_1m`, `roc_5m`, `roc_15m`) present and non-null.
     - Zero-VWAP safety yields `price_vs_vwap == 0.0` without NaNs.
     - `json.dumps(dossier, allow_nan=False)` passes with zero exceptions (RFC 8259).
     - Overbought YES evaluation executes cleanly with zero `NameError`.
     - `tests/test_gemini_call_budget.py` passes 3/3 tests cleanly.
   - Run full regression suites:
     `python -m pytest tests/test_gemini_call_budget.py tests/test_gemini_every_interval.py tests/test_gemini_dossier_panel.py tests/test_multi_confluence_indicators.py tests/test_gemini_alpha_upgrades.py tests/test_gemini_telemetry_dossier.py -v`
5. Write handoff.md and send completion message to orchestrator_12.
