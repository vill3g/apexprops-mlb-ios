# Test Infrastructure: Quantum-Grade Command Dashboard E2E Test Suite

## 1. Overview & Test Philosophy
This test infrastructure specification establishes the rigorous, opaque-box verification framework for the **Quantum-Grade Command Dashboard** under the authoritative user request (`ORIGINAL_REQUEST.md ## 2026-10-27T18:30:16Z`) and system architecture (`PROJECT.md`).

The test suite authenticates the end-to-end integration of live closed-form Black-Scholes Greeks, L2 orderbook microstructure depth imbalance, institutional defense walls, taker aggressor CVD, Dual-Engine Council debate reconciliation, active mathematical safety guards, sub-200ms REST endpoints, and zero-lag responsive DOM structure with strict Sports Universe isolation.

### Test Philosophy & Core Invariants
- **Opaque-Box & Requirement-Driven**: Tests assert strictly against specifications, interface contracts, and mathematical invariants defined in `PROJECT.md` and `ORIGINAL_REQUEST.md`. No test depends on hidden implementation tricks or bypasses real logic.
- **Progressive Testability & Independence**: Each test is fully self-contained, isolated, and deterministic. Caches, mocking contexts, and test data are cleaned up in fixtures to prevent test order dependencies or cross-test contamination.
- **Authoritative Expected Output Derivation**: Every assertion derives its expected values directly from first-principles mathematical formulas:
  - Black-Scholes binary option valuation: $d_1 = \frac{\ln(S/K) + 0.5 \sigma^2 t}{\sigma \sqrt{t}}$, $d_2 = d_1 - \sigma \sqrt{t}$, Fair Call $P(\text{YES}) = N(d_2)$, Fair Put $P(\text{NO}) = 1 - N(d_2)$.
  - Digital Greeks: Digital Delta $\Delta = \frac{N'(d_2)}{S \sigma \sqrt{t}}$, Digital Gamma $\Gamma = -\frac{N'(d_2) d_1}{S^2 \sigma^2 t}$, Theta Velocity $\Theta$ decay per second.
  - Orderbook Depth Imbalance: $\text{OBI} = \frac{\text{BidVol} - \text{AskVol}}{\text{BidVol} + \text{AskVol}}$.
  - Institutional Defense Walls: Single price level liquidity $\ge 3.5\times$ the average level depth.
  - Dual-Engine Confluence: Boost factor $1.10\times$ on unanimous agreement, clamped to $95.0\%$.
  - Active Math Vetoes: Spot-Above-Strike guard, Oversold Shorting Ban, Cushion Boundaries, and Physical Trend Alignment.
- **Sub-200ms Latency SLA**: Telemetry endpoints (`/api/engine/status`, `/api/engine/council`, `/api/btc/dossier`) must return valid JSON in under 200ms without throwing 500 errors.
- **Zero-Regression & Sports Universe Isolation**: The crypto command panel (`#gemini-live-dossier-card`) must be completely hidden in the sports universe (`body.universe-sports`), and sports operations must remain 100% operational with zero cross-universe database contamination.

- **Test Runner**: `pytest` (Python 3.12)
- **Primary Test Target**: `tests/test_quantum_command_dashboard.py`
- **Pass Threshold**: 100% pass rate across completed milestones with zero unhandled exceptions.

---

## 2. Feature Inventory & Interface Contract Mapping

| # | Feature ID & Name | Scope / Interface Contract | Primary Test Tier |
|---|-------------------|----------------------------|-------------------|
| 1 | **Digital Greeks Telemetry Pipeline** | Closed-form Black-Scholes binary Greeks: Digital Delta ($\Delta$), Gamma Cliff ($\Gamma$), Theta Velocity ($\Theta$), $d_2$ score, cliff risk classification | Tier 1, Tier 2 |
| 2 | **L2 Depth Imbalance & Skew** | Top-5 and Top-25 orderbook depth imbalance, distance-weighted exponential skew $w_i = e^{-0.08 i}$, institutional pressure categorization | Tier 1, Tier 2 |
| 3 | **Institutional Defense Walls** | Liquidity cluster detection where a single price level holds $\ge 3.5\times$ average level volume (`BID_WALL` vs `ASK_WALL`) | Tier 1, Tier 2 |
| 4 | **Whale Tape & Taker Aggressor CVD** | 50+ contract whale block sweeps, taker volume ratio (>= 65% buy -> `STRONG_TAKER_BUYING_AGGRESSION`), net aggressor CVD delta | Tier 1, Tier 2 |
| 5 | **Dual-Engine Council Reconciliation** | Normalized multi-model consensus stream between Lead Tactical Trader (Gemini Key 1) and Risk Challenger (Gemini Key 2 / Claude Sonnet 5.5) | Tier 1, Tier 3 |
| 6 | **Active Math Veto: Spot-Above-Strike** | Veto contrarian NO proposals when spot is $> \text{Strike} + 0.15\text{ ATR}$ with $\text{BB slope} \ge 0$ (veto to PASS, or flip to YES in Every-Interval Trading) | Tier 1, Tier 3 |
| 7 | **Active Math Veto: Oversold Shorting Ban** | Block NO entry when $\text{RSI} < 42$ and $\text{BB \%b} < 0.15$ unless 1m CVD confirms dumping ($< -15,000$) | Tier 1, Tier 3 |
| 8 | **Active Math Veto: Cushion Boundaries** | Strategic caution when spot is within pin-risk buffer ($|\text{Spot} - \text{Strike}| < \text{min\_cushion}$) and confidence $< 75\%$ | Tier 1, Tier 2 |
| 9 | **Active Math Veto: Trend Alignment** | Veto counter-trend trades against dominant EMA9/EMA21 and VWAP trend alignment | Tier 1, Tier 3 |
| 10 | **Status Endpoint (`/api/engine/status`)** | Multi-universe system health, crypto engine mode, worker loops, sub-200ms response | Tier 1, Tier 4 |
| 11 | **Council Endpoint (`/api/engine/council`)** | Normalized council consensus, Lead vs Challenger thesis, and active math guard telemetry | Tier 1, Tier 4 |
| 12 | **Live Dossier Endpoint (`/api/btc/dossier`)** | Live quant dossier including Greeks, microstructure, whale tape, and decision thesis in sub-200ms | Tier 1, Tier 4 |
| 13 | **DOM Structure & Unique IDs** | Scoped `#gemini-live-dossier-card`, unique prefix `qt-`, zero duplicate DOM IDs across SPA | Tier 1 |
| 14 | **Sports Universe Isolation** | Strict isolation verifying `#gemini-live-dossier-card` is silenced/hidden in Sports and zero cross-universe state leakage | Tier 1, Tier 4 |
| 15 | **Boundary & Corner Case Hardening** | Zero/negative cushions, extreme RSI (<10, >90), ATM pin-risk deadzones, empty caches, missing payload keys | Tier 2 |
| 16 | **Cross-Feature Pairwise Combinations** | High Gamma Cliff + Unanimous Confluence; Spot-Above-Strike + NO proposal; Oversold Ban + EIT flip; Multi-Asset Switching | Tier 3 |
| 17 | **15-Minute Interval Lifecycle Simulation** | End-to-end simulation: T+0 opening -> T+35 prefetch -> Council debate -> Greeks & Microstructure -> Endpoint delivery | Tier 4 |
| 18 | **SLA Latency Verification (< 200ms)** | Concurrent repeated requests proving sub-200ms response times for all telemetry endpoints | Tier 4 |

---

## 3. 4-Tier Test Architecture & Directory Layout

### Directory Layout
```
kalshi-ai-trader/
├── TEST_INFRA.md                          # Test infrastructure specification (this document)
├── TEST_READY.md                          # Final test suite summary & execution report
├── tests/
│   ├── test_quantum_command_dashboard.py  # Primary Comprehensive 4-Tier Opaque-Box Test Suite
│   ├── conftest.py                        # Shared test fixtures, mock data, and app client
├── backend/
│   ├── btc/
│   │   ├── intelligence_enhancer.py       # Analytical Black-Scholes Greeks, Kraken walls, Coinbase CVD
│   │   ├── gemini_panel.py                # Panel summary serialization and telemetry preservation
│   │   ├── gemini_15m_gate.py             # Interval execution, master caching, tape reading
│   │   └── council_arbiter.py             # Dual-Engine consensus reconciliation and math safety guards
│   ├── engine/
│   │   └── microstructure_engine.py       # Top-5/Top-25 orderbook depth imbalance and 3.5x defense walls
│   └── routes/
│       ├── engine.py                      # REST endpoints (/api/btc/dossier, /api/engine/council, /api/engine/status)
│       └── engine_sports.py               # Sports router maintaining universe isolation
└── static/
    └── saas_dashboard.html                # Cyber-Terminal Head Trader command panel & DOM hierarchy
```

### 4-Tier Architecture Diagram
```
+---------------------------------------------------------------------------------------+
|                                    TIER 4                                             |
|                         Real-World Application Scenarios                              |
|  * Simulated Full 15-Minute Interval Lifecycle (T+0 -> T+35 -> Debate -> Delivery)    |
|  * Sub-200ms REST Endpoint SLA Latency Verification (p95 < 200ms across 20 iterations) |
|  * Strict Sports & Crypto Universe Isolation Audit (Zero Database / Cache Contamination)|
+---------------------------------------------------------------------------------------+
                                           ^
+---------------------------------------------------------------------------------------+
|                                    TIER 3                                             |
|                         Pairwise & Cross-Feature Combinations                         |
|  * High Gamma Cliff Edge (|d2| < 0.25) + Unanimous Council Agreement                  |
|  * Spot-Above-Strike Veto + Lead NO Proposal (Normal PASS vs EIT Flip to YES)         |
|  * Oversold Condition (RSI < 42, BB %b < 0.15) + Lead NO Proposal + CVD Divergence    |
|  * Multi-Asset Dynamic Parameter Adaptation (BTC vs ETH vs SOL volatility & cushions) |
|  * Macro Event Horizon Volatility Freeze + Lead YES Proposal Veto                     |
+---------------------------------------------------------------------------------------+
                                           ^
+---------------------------------------------------------------------------------------+
|                                    TIER 2                                             |
|                         Boundary & Corner Cases                                       |
|  * At-The-Money Pin-Risk Deadzone (S = K, sec_remaining -> 0) -> Maximum Gamma Cliff  |
|  * Expired Interval (t <= 0) and Non-Positive Strikes (K <= 0) Graceful Handling     |
|  * Extreme RSI Boundaries (< 10 deep oversold, > 90 deep overbought)                  |
|  * Zero Cushion (|S - K| = 0) with Low Conviction -> CRO Buffer Veto to PASS          |
|  * Empty Orderbooks (0 bids/asks) and Empty / Corrupted Cache Payloads                |
|  * Taker Aggressor CVD Volume Outliers (> 1,000,000 contracts)                        |
+---------------------------------------------------------------------------------------+
                                           ^
+---------------------------------------------------------------------------------------+
|                                    TIER 1                                             |
|                         Feature Coverage (Primary Behavior)                           |
|  * Digital Delta, Gamma Cliff, Theta Velocity, d2 Score, Dislocation Edge             |
|  * Orderbook Depth Imbalances (Top-5, Top-25, Distance-Weighted Skew)                 |
|  * Institutional Defense Wall Detection (>= 3.5x clustering, BID_WALL vs ASK_WALL)     |
|  * Whale Tape & Taker Aggressor CVD Bias (>= 65% Buy Aggression vs <= 35% Sell)       |
|  * Dual-Engine Council Consensus & 1.10x Unanimous Conviction Boost                   |
|  * Active Math Veto Shields (Spot-Above-Strike, Oversold Ban, Cushion, Trend Align)  |
|  * REST Endpoints (/api/engine/status, /api/engine/council, /api/btc/dossier)         |
|  * HTML DOM Scoping (#gemini-live-dossier-card, unique IDs, Sports CSS Isolation)    |
+---------------------------------------------------------------------------------------+
```

---

## 4. Authoritative Expected Output Derivation

All expected values are mathematically derived from first principles and documented specifications:

### 1. Black-Scholes Binary Option Pricing & Digital Greeks
For a European digital cash-or-nothing call paying \$1 if $S_T > K$:
$$d_1 = \frac{\ln(S/K) + 0.5 \sigma^2 t}{\sigma \sqrt{t}}, \quad d_2 = d_1 - \sigma \sqrt{t} = \frac{\ln(S/K) - 0.5 \sigma^2 t}{\sigma \sqrt{t}}$$
$$P(\text{YES}) = N(d_2), \quad P(\text{NO}) = 1 - N(d_2)$$
$$\Delta_{\text{digital}} = \frac{N'(d_2)}{S \sigma \sqrt{t}} = \frac{1}{S \sigma \sqrt{2\pi t}} \exp\left(-\frac{d_2^2}{2}\right)$$
$$\Gamma_{\text{digital}} = -\frac{N'(d_2) d_1}{S^2 \sigma^2 t} = -\frac{d_1}{S^2 \sigma^2 t \sqrt{2\pi}} \exp\left(-\frac{d_2^2}{2}\right)$$
$$\Theta_{\text{digital}} = \frac{N'(d_2)}{\text{sec\_per\_year}} \left[ \frac{\ln(S/K)}{2 t \sigma \sqrt{t}} - \frac{\sigma}{2\sqrt{t}} \right]$$

- **Cliff Risk Classification**:
  $$\text{If } |d_2| < 0.25 \implies \text{"HIGH\_GAMMA\_CLIFF (High pin volatility)"}$$
  $$\text{Else } \implies \text{"MOMENTUM\_CONVICTION"}$$

### 2. Orderbook Microstructure & Defense Wall Clustering
- **Top-5 Depth Imbalance**:
  $$\text{Imbalance}_5 = \frac{\sum_{i=1}^{5} \text{BidSize}_i - \sum_{i=1}^{5} \text{AskSize}_i}{\max\left(10^{-6}, \sum_{i=1}^{5} \text{BidSize}_i + \sum_{i=1}^{5} \text{AskSize}_i\right)}$$
- **Distance-Weighted Book Skew**:
  $$W_{\text{bids}} = \sum_{i=1}^{25} \text{BidSize}_i \cdot e^{-0.08 i}, \quad W_{\text{asks}} = \sum_{i=1}^{25} \text{AskSize}_i \cdot e^{-0.08 i}$$
  $$\text{Skew}_{\text{weighted}} = \frac{W_{\text{bids}} - W_{\text{asks}}}{\max(10^{-6}, W_{\text{bids}} + W_{\text{asks}})}$$
- **Institutional Defense Wall Clustering**:
  $$\text{AvgBidLvl} = \frac{1}{25} \sum_{i=1}^{25} \text{BidSize}_i, \quad \text{AvgAskLvl} = \frac{1}{25} \sum_{i=1}^{25} \text{AskSize}_i$$
  $$\text{Bid Wall Trigger: } \max(\text{BidSize}) \ge 3.5 \times \text{AvgBidLvl} \quad \text{and} \quad \max(\text{BidSize}) > 1.5 \times \max(\text{AskSize})$$

### 3. Dual-Engine Council Reconciliation & Active Math Veto Rules
- **Unanimous Agreement**:
  $$\text{If } \text{Direction}_{\text{Lead}} == \text{Direction}_{\text{Challenger}} \implies \text{Boosted Conf} = \min(95.0, \text{round}(\text{Conf}_{\text{Lead}} \times 1.10, 1))$$
- **Spot-Above-Strike Guard**:
  $$\text{Condition: } \text{Lead} == \text{"NO"} \quad \land \quad (S - K) > \max(15.0, 0.15 \cdot \text{ATR}) \quad \land \quad \text{BB}_{\text{slope}} \ge 0.0$$
  - `allow_pass == True`: Veto to `PASS`, `mode == "SPOT_ABOVE_STRIKE_PASS"`.
  - `allow_pass == False` (Every-Interval Trading): Flip to `YES`, `confidence == 68.0`, `mode == "SPOT_ABOVE_STRIKE_YES"`.
- **Oversold Shorting Ban**:
  $$\text{Condition: } \text{Lead} == \text{"NO"} \quad \land \quad \text{RSI} < 42.0 \quad \land \quad \text{BB}_{\%b} < 0.15 \quad \land \quad \text{CVD} > -15,000.0$$
  - `allow_pass == True`: Veto to `PASS`, `mode == "OVERSOLD_SHORT_BAN_PASS"`.
  - `allow_pass == False`: Flip to `YES`, `confidence == 68.0`, `mode == "OVERSOLD_BOUNCE_YES"`.

---

## 5. Coverage Matrix & Test Inventory (48 Tests)

| Tier | Category / Feature | Test Functions in `test_quantum_command_dashboard.py` | Count |
|---|---|---|---|
| **Tier 1** | Digital Greeks Pipeline | `test_tier1_greeks_deep_itm_call`, `test_tier1_greeks_deep_otm_call`, `test_tier1_greeks_atm_gamma_cliff`, `test_tier1_greeks_multi_asset_volatility`, `test_tier1_greeks_dislocation_edge_detection` | 5 |
| **Tier 1** | L2 Depth Imbalance & Walls | `test_tier1_microstructure_heavy_bid_imbalance`, `test_tier1_microstructure_heavy_ask_imbalance`, `test_tier1_microstructure_bid_wall_detection`, `test_tier1_microstructure_ask_wall_detection`, `test_tier1_microstructure_distance_weighted_skew` | 5 |
| **Tier 1** | Whale Tape & Taker Aggressor CVD | `test_tier1_taker_aggressor_strong_buy_bias`, `test_tier1_taker_aggressor_strong_sell_bias`, `test_tier1_taker_aggressor_balanced_flow`, `test_tier1_whale_tape_sweeps_and_block_trades`, `test_tier1_rolling_greeks_and_cvd_tracker` | 5 |
| **Tier 1** | Dual-Engine Council & Math Guards | `test_tier1_council_unanimous_confluence_boost`, `test_tier1_council_spot_above_strike_guard_pass`, `test_tier1_council_oversold_shorting_ban_pass`, `test_tier1_council_cushion_boundary_cro_caution`, `test_tier1_council_trend_alignment_bullish_uptrend_guard` | 5 |
| **Tier 1** | REST Endpoints & Contracts | `test_tier1_endpoint_engine_status_sub200ms`, `test_tier1_endpoint_engine_council_contract`, `test_tier1_endpoint_btc_dossier_contract`, `test_tier1_endpoint_multi_asset_dossier_support`, `test_tier1_endpoint_in_memory_cache_speed` | 5 |
| **Tier 1** | DOM Structure & Isolation | `test_tier1_dom_html_syntax_and_unclosed_tags`, `test_tier1_dom_dossier_card_container_hierarchy`, `test_tier1_dom_unique_element_ids_no_duplicates`, `test_tier1_dom_sports_universe_isolation_rule`, `test_tier1_dom_investments_universe_isolation_rule` | 5 |
| **Tier 2** | Boundary & Corner Cases | `test_tier2_boundary_zero_or_negative_sec_remaining`, `test_tier2_boundary_non_positive_strike_price`, `test_tier2_boundary_exact_atm_pin_risk_deadzone`, `test_tier2_boundary_extreme_oversold_rsi_under_10`, `test_tier2_boundary_extreme_overbought_rsi_above_90`, `test_tier2_boundary_zero_spot_cushion_cro_veto`, `test_tier2_boundary_empty_master_cache_handling`, `test_tier2_boundary_empty_orderbook_depth`, `test_tier2_boundary_massive_taker_cvd_volume_outlier`, `test_tier2_boundary_corrupted_dossier_payload_safety` | 10 |
| **Tier 3** | Pairwise Combinations | `test_tier3_pairwise_gamma_cliff_and_unanimous_agreement`, `test_tier3_pairwise_spot_above_strike_veto_eit_flip`, `test_tier3_pairwise_oversold_ban_with_cvd_dumping_divergence`, `test_tier3_pairwise_multi_asset_cushion_adaptation`, `test_tier3_pairwise_macro_freeze_with_lead_proposal` | 5 |
| **Tier 4** | Real-World Scenarios | `test_tier4_realworld_15m_interval_lifecycle_simulation`, `test_tier4_realworld_sub200ms_sla_latency_verification`, `test_tier4_realworld_sports_and_crypto_universe_isolation` | 3 |
| **Total** | **All 4 Tiers** | **Comprehensive Opaque-Box E2E Test Suite** | **48 Tests** |

---

## 6. Execution Instructions
To execute the complete test suite:
```bash
pytest tests/test_quantum_command_dashboard.py -v
```

To run with timing benchmarks verifying sub-200ms latency:
```bash
pytest tests/test_quantum_command_dashboard.py -k "latency or endpoint" -v --durations=10
```
