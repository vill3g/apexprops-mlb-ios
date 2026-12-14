---
description: "Sports Ladder Loss-Prevention Guardrails: External EV veto, Vegas O/U cushion on Unders, Alt Spread priority, and accurate MVE fill accounting"
globs: ["backend/sports_engine/**/*.py", "backend/routes/engine_sports.py", "backend/data/ladder_custom_configs.json"]
---

# Sports Ladder Loss-Prevention Guardrails

1. **Independent Fair-Value & Negative-EV Veto (`STANDARD` Core Ladder)**:
   - Never score or select `KXNBAGAME` candidates using Kalshi bid/ask alone.
   - Cross-check ESPN/DraftKings devigged ML (`dk_prob`) and ESPN BPI (`bpi_prob`). Veto legs where `(kalshi_ask - dk_prob) > 0.035` or `(kalshi_ask - bpi_prob) > 0.055`, and mark cached `PENDING` steps stale if live ask drifts `>= 0.03`.

2. **Shootout & Overtime Protection (`ROLLOVER_90` `TOTAL NO` Unders)**:
   - Prioritize OT-immune Alt Blowout Spreads (`SPREAD NO`) over `TOTAL NO` Unders when selecting 1 leg per game.
   - Require both deep static ceilings AND ESPN/Vegas `overUnder` (`espn_ou`) cushion on Total Unders (`Q4_CLOCK_GUARD`):
     - **NBA**: `strike >= 256.5` and `(strike - espn_ou) >= 34.0`
     - **NFL**: `strike >= 68.5` and `(strike - espn_ou) >= 26.0`
     - **NCAAF**: `strike >= 76.5` and `(strike - espn_ou) >= 28.0`

3. **NHL Total Over Guard (`KXNHLTOTAL YES`)**:
   - Ban NHL Total Over `>= 4.5` goals (`KXNHLTOTAL-*-5`, `-6`, etc. on `YES` side) across all ladders (`STANDARD`, `ROLLOVER_90`, `SHADOW_INCOME`).
   - For `KXNHLTOTAL` Over 3.5 (`YES`), require `price >= 0.90` (on `ROLLOVER_90`) and `espn_ou >= 6.0` (when available) to avoid `5.5` O/U goalie duels (`2-1` losses), and cap at `<= 1` `KXNHLTOTAL YES` leg per ticket.

4. **Honor Customize Guards & Never Auto-Enable**:
   - Every `ROLLOVER_90` customize chip (`NBA_NHL_MLB`, `NFL_NCAAF`, `SOCCER_9`, `BAN_NBA_OVERS`, `Q4_CLOCK_GUARD`, `ALT_SPREADS_UNDERS`) must be enforced in candidate extraction, while keeping `ALT_SPREADS_UNDERS` active in default configs so Alt Spreads remain available.
   - Always record actual Kalshi MVE fill `entry_price` and `cost` into `sports_ladder_steps`, and never auto-enable any ladder (`is_enabled=0`).
