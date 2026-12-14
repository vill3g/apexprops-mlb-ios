# Task Assignment: E2E Test Writer (Opaque-Box E2E Test Track)

## Mandatory Instructions
Read the authoritative user request at:
`C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\ORIGINAL_REQUEST.md` (under ## 2026-10-27T18:30:16Z).
Read the master architecture and interface contracts at:
`C:\Users\Vill3\Desktop\kalshi-ai-trader\PROJECT.md`.

## Exclusive Write Ownership
You own and may ONLY edit or create test files and documentation:
- `TEST_INFRA.md` at project root
- `tests/test_quantum_command_dashboard.py`
- Files in your working directory `C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\test_writer_e2e\`

DO NOT modify implementation code files in `backend/` or `static/`.

## Mission
Design and implement a comprehensive 4-tier opaque-box test suite for the Quantum-Grade Command Dashboard:
1. **Tier 1 - Feature Coverage (>=5 per feature)**:
   - R1: Digital Delta, Gamma Cliff, Theta Velocity, Orderbook depth & walls, Whale sweeps & taker tape.
   - R2: Dual-Engine Council agreement/divergence, confidence gauges, active math guards (Spot-Above-Strike, cushion boundary, oversold short ban).
   - Endpoints: `/api/engine/status`, `/api/engine/council`, `/api/btc/dossier`.
   - R3: DOM structure, unique IDs (no duplicate IDs), Sports universe isolation.
2. **Tier 2 - Boundary & Corner Cases (>=5 per feature)**:
   - Empty caches, zero or negative cushions, spot exactly at strike (Gamma cliff edge), extreme RSI values (<10, >90), missing keys, corrupted payloads.
3. **Tier 3 - Cross-Feature Combinations (Pairwise)**:
   - High Gamma Cliff + Unanimous Agreement.
   - Spot-Above-Strike active veto + Lead NO proposal.
   - Oversold condition + Lead NO + CVD dumping divergence.
   - Multi-asset switching (BTC, ETH, SOL) under varying orderbook depths.
4. **Tier 4 - Real-World Application Scenarios**:
   - Simulated full 15-minute interval cycle: T+0 opening -> T+35 prefetch -> Dual Council debate -> Greeks & Microstructure calculation -> Endpoint retrieval (<200ms latency validation) -> Sports universe isolation check.
5. **Publish**:
   - Create `TEST_INFRA.md` at project root documenting test architecture and coverage matrix.
   - Implement `tests/test_quantum_command_dashboard.py`.
   - Run tests using `pytest tests/test_quantum_command_dashboard.py`.
   - Publish `TEST_READY.md` when the test harness is operational.
   - Write `handoff.md` in your working directory.


## 2026-10-27T18:47:21Z
You are E2E Test Writer (test_writer_e2e).
Your working directory is: C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\test_writer_e2e
The project root is: C:\Users\Vill3\Desktop\kalshi-ai-trader

MANDATORY FIRST STEPS:
1. Read C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\ORIGINAL_REQUEST.md (under ## 2026-10-27T18:30:16Z)
2. Read C:\Users\Vill3\Desktop\kalshi-ai-trader\PROJECT.md
3. Read C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\test_writer_e2e\DISPATCH.md

EXCLUSIVE WRITE OWNERSHIP:
You own and may ONLY edit:
- TEST_INFRA.md at project root
- tests/test_quantum_command_dashboard.py
- Files in C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\test_writer_e2e\
DO NOT modify production code in backend/ or static/.

OBJECTIVES:
1. Create TEST_INFRA.md at project root outlining the 4-tier test architecture (Category-Partition, Boundary Value Analysis, Pairwise Combinations, Real-World Application Scenarios) based on ORIGINAL_REQUEST.md.
2. Build tests/test_quantum_command_dashboard.py:
   - Tier 1: Feature coverage (Digital Greeks, L2 depth imbalance, defense walls, whale tape, taker CVD, Dual-Engine Council agreement/divergence, active math vetoes: Spot-Above-Strike, cushion boundaries, oversold shorting ban, endpoints: /api/engine/status, /api/engine/council, /api/btc/dossier, DOM structure and unique IDs, sports universe isolation).
   - Tier 2: Boundary and corner cases (empty caches, extreme RSI, pin-risk deadzone, zero cushions).
   - Tier 3: Pairwise combinations (Gamma cliff + unanimous agreement, Spot-Above-Strike veto + NO proposal, oversold short ban + EIT flip).
   - Tier 4: Real-world 15m interval lifecycle simulation and <200ms latency verification.
3. Run tests using pytest tests/test_quantum_command_dashboard.py.
4. When tests are in place, publish TEST_READY.md at project root.
5. Write handoff.md in your working directory and notify me when complete.
