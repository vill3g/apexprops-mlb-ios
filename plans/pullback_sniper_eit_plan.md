# Implementation Plan: EIT Pullback Sniper Mode (`3–7m` Lowest-Entry Stalker)

## Goal
Add an optional **EIT Pullback Sniper** mode (`eit_pullback_sniper_enabled`) that works like **Every-Interval Trading (EIT)** by locking in the AI Head Trader Council's authoritative `YES` / `NO` prediction at `T+55s`, **but instead of buying immediately at the open**, stalks the contract for **3 to 7 minutes** to capture the lowest entry price possible when price pulls back and shows indicator-backed exhaustion/inflection—falling back to a standard EIT buy (`<= 70¢`) if the window expires without a pullback.

> [!IMPORTANT]
> **Confirmed Trading Rules (Locked from User Preferences)**
> 1. **Window-End True-EIT Fallback**: If the `3–7m` wait window finishes without an earlier pullback trigger, the engine still enters the AI's predicted side as long as the ask is `<= 70¢` (and `>= 30¢`), ensuring steady trend runs are not missed.
> 2. **`30¢` Pullback Discount Floor & Zero Side-Flipping**: Temporary pullbacks on the AI's predicted contract can dip below the standard `45¢` floor (e.g., `56¢ -> 36¢–44¢`). Pullback Sniper **disables** the `<45¢` side-flipper and allows buying the AI's predicted side down to **`30¢`** in both `PAPER` and `LIVE` modes **only while higher-timeframe structure holds** (blocking `<30¢` thesis-broken collapses and **never** flipping against the AI's prediction).
> 3. **Dynamic `3–7m` Window + User Selector**: Defaults to **`AUTO (3–7m)`** (adapting between `3m` in high-volatility fast moves and `7m` in slow/choppy regimes via `ATR percentile` & `vol_ratio`), with a `3m–7m` max-wait selector right beneath the toggle in Settings.

---

## Architecture & Execution Flow

```mermaid
flowchart TD
    A["T+35s: Prefetch Gemini + Claude Council (allow_pass=False)"] --> B["T+55s: Lock Authoritative AI Prediction (YES or NO) + Record Opening Ask & Spot"]
    B --> C{"EIT Pullback Sniper Enabled?"}
    C -- "No (Standard EIT)" --> D["Immediate Entry at T+55s ($0.45 - $0.70 Corridor)"]
    C -- "Yes" --> E["Initialize Stalking Session (Dynamic 3m-7m Deadline via ATR Percentile or User Override)"]
    E --> F["Every 4s Tick: Update Rolling Min Ask + Evaluate 1m & 15m Pullback Indicators"]
    F --> G{"Ask < $0.30 or Macro Structure Broken?"}
    G -- "Yes" --> H["Hold / Block (<30c Thesis Collapse Guard - Never Flip Side)"]
    G -- "No ($0.30 <= Ask <= $0.70)" --> I{"Pullback Exhaustion + Micro-Inflection Confirmed?"}
    I -- "Yes (e.g. Ask Discount + RSI/BB%b Curl + VWAP/EMA Support + Wick/VSA/CVD Turn)" --> J["FIRE SNIPE ENTRY on AI Side ($0.30 - $0.70)"]
    I -- "No, Still Dipping or Flat" --> K{"3-7m Stalking Window Expired?"}
    K -- "No" --> F
    K -- "Yes" --> L{"Ask Within [$0.30, $0.70]?"}
    L -- "Yes" --> M["FIRE DEADLINE EIT FALLBACK ENTRY on AI Side"]
    L -- "No (>70c Runaway or <30c Collapse)" --> N["Skip Interval Safely (No Top-Chasing >70c)"]
```

---

## Existing App Indicators Used to Anticipate the Pullback Bottom

The new engine in [eit_pullback_sniper.py](file:///C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/btc/eit_pullback_sniper.py) reuses indicators already computed in [indicators.py](file:///C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/btc/indicators.py) across a shared `8s`-cached `1m` DataFrame + the existing `15m` `df_ind_base` DataFrame (symmetric for `YES` dips and `NO` bounces):

| Signal Category | Existing App Fields Used | Bullish Pullback Bottom (`AI = YES`) | Bearish Bounce Top (`AI = NO`) | Max Weight |
| :--- | :--- | :--- | :--- | :---: |
| **1. Contract Ask Discount & Cup Inflection** | `yes_ask` / `no_ask`, `initial_ask`, `min_seen_ask` | Ask pulled back `>= 3¢–12¢+` below `initial_ask` (or sits in `30¢–48¢` value zone) **and** stops making new 4s lows (`+1¢..+3¢` bounce off `min_seen_ask`, avoiding falling knives) | `no_ask` discounted `>= 3¢–12¢+` below `initial_ask` **and** ticks `+1¢..+3¢` off `min_seen_ask` | `30 pts` |
| **2. `1m` Oscillator Stretch & Curl** | `rsi` (`14`), `bb_pct_b`, `macd_hist_momentum`, `detect_rsi_divergences` | `1m RSI <= 38` (or `-10` RSI pullback from `T+55s`) curling up (`rsi[-1] > rsi[-2]`), `1m bb_pct_b <= 0.20` reclaiming, or `BULLISH_RSI_DIVERGENCE` | `1m RSI >= 62` curling down (`rsi[-1] < rsi[-2]`), `1m bb_pct_b >= 0.80` rolling over, or `BEARISH_RSI_DIVERGENCE` | `25 pts` |
| **3. Structural Confluence Zone Test** | `vwap`, `ema_9`, `ema_21`, `poc`, `detect_fair_value_gaps`, `strike` | Spot pulls back into `1m/15m VWAP`, `15m EMA9/EMA21`, trailing `POC`, `BULLISH_FVG`, or tests `strike` while `15m` structure holds | Spot bounces up into `VWAP`, `EMA9/EMA21`, trailing `POC`, `BEARISH_FVG`, or `strike` resistance from below | `20 pts` |
| **4. Wick Absorption, VSA & CVD Turn** | `vsa_absorption`, `sfp_score`, `cvd_acceleration`, `1m` wick ratio | `1m` lower absorption wick `>= 38%`, `vsa_absorption >= 1.15`, `sfp_score > 0` (20-bar low liquidity sweep & reclaim), or `cvd_acceleration` turning positive | `1m` upper rejection wick `>= 38%`, `vsa_absorption >= 1.15`, `sfp_score < 0` (20-bar high sweep & reject), or `cvd_acceleration` turning negative | `25 pts` |

- **Anti-Falling-Knife Guard**: Even when RSI is oversold, if `current_ask < prev_ask` (contract still actively printing lower lows on the current tick) **and** `1m` `roc_1m` is still accelerating against the AI's side without a climax wick/SFP, the stalker waits another tick so it buys the **turn/inflection** rather than mid-drop.
- **Macro Structure Intact Check (Required for `< 45¢` Discounts down to `30¢`)**: Allows sub-`45¢` pullback entries (`30¢–44¢`) only if spot has **not** broken against strike by more than `1.25 × 15m ATR` with aligned adverse `15m EMA9 < EMA21` momentum.

---

## Proposed File Changes

### 1. Pullback Sniper Engine Module (New File)
- **[NEW] [eit_pullback_sniper.py](file:///C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/btc/eit_pullback_sniper.py)**
  - Thread-safe per-`(user_id, interval_id)` session registry (`_SNIPER_SESSIONS`, auto-pruned across intervals) plus latest per-`(asset, interval_id)` telemetry snapshot for the live dashboard HUD.
  - `compute_dynamic_wait_seconds(df_ind_15m, user_max_wait_minutes)` -> maps `0` (`AUTO`) to `180s–420s` (`3m–7m`) using `compute_atr_percentile(df_ind_15m)` and `vol_ratio`, or honors explicit `3..7` minute user override (`180s..420s`).
  - `evaluate_pullback_sniper_tick(...)` -> computes the `0–100` exhaustion/inflection score, enforces the anti-falling-knife check, validates macro structure for `30¢–44¢` discounts, and returns `{action: "WAIT" | "FIRE_SNIPE" | "FIRE_DEADLINE" | "BLOCK_THESIS_BROKEN", target_side, min_floor_dollars, reason, telemetry}`.

### 2. Execution & Order Corridor Plumbing
- **[MODIFY] [saas_broadcaster.py](file:///C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/btc/auto_executor/saas_broadcaster.py)**
  - Treat `eit_pullback_sniper_enabled` as activating the EIT `T+35s` prefetch + `T+55s` forced-directional AI lock (`is_eit_family = is_gemini_every_interval or is_eit_pullback_sniper`) at [L468](file:///C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/btc/auto_executor/saas_broadcaster.py#L468) and [L878-L918](file:///C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/btc/auto_executor/saas_broadcaster.py#L878-L918).
  - For initial entries (`_is_initial_entry`) when `is_eit_pullback_sniper` is ON:
    - Lock the AI's `T+55s` `target_side` (`YES` or `NO`) in the sniper session so mid-interval noise never flips the AI's original thesis.
    - Run `evaluate_pullback_sniper_tick(...)` using a shared `8s`-TTL `1m` indicator cache + `df_ind_base`; return early while `action == "WAIT"` (logging/publishing live stalking progress).
  - **Corridor & Anti-Flip Safeguards** ([L1707-L1805](file:///C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/btc/auto_executor/saas_broadcaster.py#L1707-L1805)):
    - Bypass the `< \$0.45` `Every-Interval Zero-Pass Flipper` (`L1713-1726`) when `is_eit_pullback_sniper` is active—**never** flip `YES <-> NO`.
    - Set `MINIMUM_CORRIDOR_FLOOR = 0.30` and `EMPIRICAL_FLOOR = 0.30` when `sniper_discount_authorized=True` (keeping `effective_ceiling = 0.70`).
    - Prevent Claude Haiku Sentinel (`L1793-1799`) from flipping `side` against the locked AI direction during sniper execution, and prepend the Sniper catalyst (e.g., `"🎯 EIT Pullback Sniper: Bought YES @ $0.43 (-13¢ vs $0.56 open | Score 78: 1m RSI 35 curl + VWAP test)"`) to `forecast["catalysts"]`.
    - Pass `min_price_floor_dollars=EMPIRICAL_FLOOR` (`0.30` when sniper-authorized, `0.45` otherwise) into `kt.place_order(...)` for both `LIVE` (`L2040`) and `PAPER` (`L2110+`) branches.
- **[MODIFY] [kalshi_trader.py](file:///C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/btc/kalshi_trader.py)**
  - Add optional `min_price_floor_dollars: float = 0.45` (clamped `>= 0.30` for non-manual orders) to [`place_order`](file:///C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/btc/kalshi_trader.py#L2065-L2290), replacing the hardcoded `0.45` literal at [L2145](file:///C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/btc/kalshi_trader.py#L2145) (paper) and [L2282](file:///C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/btc/kalshi_trader.py#L2282) (live) while preserving the exact `\$0.45` default for all other trading modes.

### 3. Database, Auth Settings, Admin & Live Telemetry API
- **[MODIFY] [models.py](file:///C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/database/models.py)**
  - Add `"eit_pullback_sniper_enabled": "BOOLEAN DEFAULT 0"` and `"eit_sniper_max_wait_minutes": "INTEGER DEFAULT 0"` to `REQUIRED_COLUMNS` + helper `update_user_eit_pullback_sniper(...)`.
- **[MODIFY] [routes.py](file:///C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/auth/routes.py) & [admin_routes.py](file:///C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/auth/admin_routes.py)**
  - Add `eit_pullback_sniper_enabled: Optional[bool]` and `eit_sniper_max_wait_minutes: Optional[int]` (`0` or `3..7`) to `UpdateSettingsRequest`, user profile responses, settings persistence, `ex.ai_settings`, and admin user update endpoints; invalidate `_saas_users_cache` immediately on toggle change.
- **[MODIFY] [engine.py](file:///C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/routes/engine.py)**
  - Attach `sniper_stalker` telemetry to `/api/engine/gemini-dossier` so the frontend renders live stalking progress every poll cycle.

### 4. Dashboard Settings Toggle, Window Selector & Live Stalking HUD
- **[MODIFY] [saas_dashboard.html](file:///C:/Users/Vill3/Desktop/kalshi-ai-trader/static/saas_dashboard.html)** (plus admin sync in [admin_mobile.html](file:///C:/Users/Vill3/Desktop/kalshi-ai-trader/static/admin_mobile.html) / [admin_users.js](file:///C:/Users/Vill3/Desktop/kalshi-ai-trader/static/js/admin_users.js))
  - **Settings Drawer** (directly beneath `#gemini-every-interval-row` at [L31279](file:///C:/Users/Vill3/Desktop/kalshi-ai-trader/static/saas_dashboard.html#L31279)):
    - Add `#eit-pullback-sniper-row` toggle (**EIT Pullback Sniper — 3–7m Lowest-Entry Stalker**) with active status badge (`OFF` / `STALKER ON`) and collapsible **Max Stalking Window** selector (`AUTO (3–7m Volatility Adaptive)`, `3 min`, `4 min`, `5 min`, `6 min`, `7 min`).
  - **Head Trader Dossier Card (`#gemini-live-dossier-card`)**:
    - Add a sleek, single-line `#eit-sniper-live-hud` status bar (visible only when Pullback Sniper is enabled) showing real-time stalking telemetry:
      - e.g., `🎯 SNIPER STALKING YES · Open 58¢ → Low 44¢ (Now 45¢, -13¢) · Exhaustion 76/100 · 3m 18s left`
      - Automatically switches to `⚡ SNIPED YES @ 45¢ (-13¢ saved vs Open)` once triggered.

---

## Verification & Mirror Sync Plan
1. **Dedicated Unit & Simulation Test Suite (`tests/test_eit_pullback_sniper.py`)**:
   - Test dynamic window sizing (`3m` high-ATR vs `5m` mid-ATR vs `7m` low-ATR squeeze + manual `3..7m` overrides).
   - Test anti-falling-knife hold (waits while ask is dropping fast, fires on `1m` RSI/BB%b curl + VWAP/wick inflection near the bottom).
   - Test sub-`45¢` discount execution (`30¢–44¢`) succeeds in `KalshiTrader.place_order(dry_run=True)` when `min_price_floor_dollars=0.30`, **never** flips `YES -> NO`, and still hard-blocks `< 30¢` collapses and `> 70¢` runaways.
   - Test window-end deadline fallback: enters AI's predicted side at `T+max_wait` when `30¢ <= ask <= 70¢` and skips if `ask > 70¢`.
   - Test `/api/auth/settings` persistence + `/api/engine/gemini-dossier` `sniper_stalker` payload + existing regression suites (`test_pure_chart_stat_engine.py`, `test_gemini_dossier_panel.py`, `test_challenger_m1_gate.py`).
2. **Playwright Mobile (`390×844`) & Desktop UI Verification**:
   - Verify the new Settings toggle + `3–7m` window selector and `#eit-sniper-live-hud` pill render cleanly with zero horizontal overflow.
3. **100% Dual-Repo Mirror Sync & Safe Live Reload**:
   - Sync every created/modified file identically to `C:\Users\Vill3\Desktop\ShadowTraderAi` (SHA-256 verified), keep `Vill3.G` (`user_id=7`) safely in `PAPER` mode, and reload Uvicorn on port `8058`.
