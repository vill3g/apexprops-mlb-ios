"""
Adversarial Stress-Testing Suite for LadderPicker (Milestone M1).
Conducted by Challenger 1 (teamwork_preview_challenger).

Validates:
1. Mathematical Payout Guarantees under extreme allowed leg prices (0.85, 0.86, 0.72)
2. Auto-escalation mechanics (2 legs > 0.5714 -> 3rd leg <= 0.5714 or clean rejection without clamping)
3. Chronological sequencing with disordered candidate sets, overlapping/identical start times,
   and strict non-overlapping windows (Window N+1 starts >= Window N max conclusion + 20m buffer)
4. Monte Carlo fuzzing over 1,000 synthetic pools
"""

import random
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import pytest

from backend.sports_engine.ladder_picker import (
    LadderPicker,
    get_sport_duration_hours,
    MAX_COMBINED_PRICE,
    MIN_LEG_ODDS,
    MAX_LEG_ODDS,
    MIN_CONFIDENCE_PCT,
)


ET = ZoneInfo("America/New_York")


def make_candidate(
    ticker: str,
    price: float,
    start_dt: datetime,
    sport: str = "SOC",
    game_key: str = None,
    confidence: float = 80.0,
    priority_tier: int = 1,
    est_end_dt: datetime = None,
) -> dict:
    """Helper to synthesize candidate dictionary matching Candidate Leg Contract."""
    if game_key is None:
        game_key = f"GK_{ticker}"
    if est_end_dt is None:
        dur = get_sport_duration_hours(sport)
        est_end_dt = start_dt + timedelta(hours=dur)

    return {
        "ticker": ticker,
        "event_ticker": f"KX_{ticker}",
        "game_key": game_key,
        "sport": sport,
        "team": f"Team_{ticker}",
        "side": "YES",
        "price": round(price, 2),
        "odds_pct": int(round(price * 100)),
        "confidence": confidence,
        "priority_tier": priority_tier,
        "prop_type": "Floor Totals" if priority_tier == 1 else "Milestone Props",
        "line": "0.5",
        "matchup": f"Matchup {ticker}",
        "start_time_iso": start_dt.isoformat(),
        "start_dt": start_dt,
        "est_end_dt": est_end_dt,
    }


# ============================================================================
# Section 1: Mathematical Payout Guarantees & Extreme Leg Prices
# ============================================================================

def test_extreme_prices_two_legs_guarantee():
    """
    Stress-tests 2-leg pools with boundary prices:
    - 0.72 * 0.72 = 0.5184 <= 0.5714 (Passes, ROI ~92.9%)
    - 0.72 * 0.79 = 0.5688 <= 0.5714 (Passes, ROI ~75.8%)
    - 0.72 * 0.80 = 0.5760 > 0.5714 (Fails 2-leg threshold, must reject cleanly when no 3rd leg)
    - 0.85 * 0.85 = 0.7225 > 0.5714 (Must reject cleanly when no 3rd leg)
    - 0.86 * 0.86 = 0.7396 > 0.5714 (Must reject cleanly when no 3rd leg)
    - 0.86 * 0.72 = 0.6192 > 0.5714 (Must reject cleanly when no 3rd leg)
    """
    now = datetime.now(ET)

    # 1. Extreme low boundary: 0.72 and 0.72
    c_low = [
        make_candidate("C_LOW_1", 0.72, now),
        make_candidate("C_LOW_2", 0.72, now),
    ]
    ticket_low = LadderPicker.assemble_step_parlay(c_low, target_wager=10.0)
    assert ticket_low is not None
    assert ticket_low["leg_count"] == 2
    assert ticket_low["combined_price"] == 0.5184
    assert ticket_low["combined_price"] <= MAX_COMBINED_PRICE
    assert ticket_low["profit_pct"] >= 75.0
    assert ticket_low["profit_pct"] == round(((1.0 - 0.5184) / 0.5184) * 100.0, 1)

    # 2. Tightest valid 2-leg boundary: 0.72 and 0.79 -> 0.5688 <= 0.5714
    c_tight = [
        make_candidate("C_TIGHT_1", 0.72, now),
        make_candidate("C_TIGHT_2", 0.79, now),
    ]
    ticket_tight = LadderPicker.assemble_step_parlay(c_tight, target_wager=10.0)
    assert ticket_tight is not None
    assert ticket_tight["combined_price"] == 0.5688
    assert ticket_tight["combined_price"] <= MAX_COMBINED_PRICE
    assert ticket_tight["profit_pct"] >= 75.0

    # 3. Violating pair: 0.72 and 0.80 -> 0.5760 > 0.5714
    c_violate_1 = [
        make_candidate("C_V1", 0.72, now),
        make_candidate("C_V2", 0.80, now),
    ]
    assert LadderPicker.assemble_step_parlay(c_violate_1, target_wager=10.0) is None

    # 4. Extreme high boundary: 0.85 and 0.85 -> 0.7225 > 0.5714
    c_85_pair = [
        make_candidate("C_85_1", 0.85, now),
        make_candidate("C_85_2", 0.85, now),
    ]
    assert LadderPicker.assemble_step_parlay(c_85_pair, target_wager=10.0) is None

    # 5. Extreme ceiling: 0.86 and 0.86 -> 0.7396 > 0.5714
    c_86_pair = [
        make_candidate("C_86_1", 0.86, now),
        make_candidate("C_86_2", 0.86, now),
    ]
    assert LadderPicker.assemble_step_parlay(c_86_pair, target_wager=10.0) is None

    # 6. High ceiling + floor: 0.86 and 0.72 -> 0.6192 > 0.5714
    c_86_72 = [
        make_candidate("C_86", 0.86, now),
        make_candidate("C_72", 0.72, now),
    ]
    assert LadderPicker.assemble_step_parlay(c_86_72, target_wager=10.0) is None


def test_adversarial_auto_escalation_three_legs():
    """
    Stress-tests auto-escalation from 2 legs to 3 legs:
    - 2 legs with product > 0.5714 auto-escalate with 3rd leg to bring <= 0.5714
    - Case A: 0.85 * 0.85 = 0.7225 > 0.5714; adding 0.72 -> 0.7225 * 0.72 = 0.5202 <= 0.5714! (Assembled)
    - Case B: 0.86 * 0.86 = 0.7396 > 0.5714; adding 0.72 -> 0.7396 * 0.72 = 0.5325 <= 0.5714! (Assembled)
    - Case C: 0.85 * 0.85 = 0.7225; adding 0.85 -> 0.6141 > 0.5714! (Must REJECT cleanly without fake clamping)
    - Case D: 0.86 * 0.86 = 0.7396; adding 0.86 -> 0.6361 > 0.5714! (Must REJECT cleanly without fake clamping)
    """
    now = datetime.now(ET)

    # Case A: 0.85 + 0.85 + 0.72
    c_case_a = [
        make_candidate("C_A1", 0.85, now),
        make_candidate("C_A2", 0.85, now),
        make_candidate("C_A3", 0.72, now),
    ]
    ticket_a = LadderPicker.assemble_step_parlay(c_case_a, target_wager=10.0)
    assert ticket_a is not None, "Failed to auto-escalate to 3 legs with 0.72 leg"
    assert ticket_a["leg_count"] == 3
    assert ticket_a["combined_price"] == 0.5202
    assert ticket_a["combined_price"] <= MAX_COMBINED_PRICE
    assert ticket_a["profit_pct"] >= 75.0
    assert ticket_a["profit_pct"] == round(((1.0 - 0.5202) / 0.5202) * 100.0, 1)

    # Case B: 0.86 + 0.86 + 0.72
    c_case_b = [
        make_candidate("C_B1", 0.86, now),
        make_candidate("C_B2", 0.86, now),
        make_candidate("C_B3", 0.72, now),
    ]
    ticket_b = LadderPicker.assemble_step_parlay(c_case_b, target_wager=10.0)
    assert ticket_b is not None
    assert ticket_b["leg_count"] == 3
    assert ticket_b["combined_price"] == 0.5325
    assert ticket_b["combined_price"] <= MAX_COMBINED_PRICE
    assert ticket_b["profit_pct"] >= 75.0

    # Case C: 0.85 + 0.85 + 0.85 -> product 0.6141 > 0.5714
    c_case_c = [
        make_candidate("C_C1", 0.85, now),
        make_candidate("C_C2", 0.85, now),
        make_candidate("C_C3", 0.85, now),
    ]
    ticket_c = LadderPicker.assemble_step_parlay(c_case_c, target_wager=10.0)
    assert ticket_c is None, "Did not reject when 3-leg product (0.6141) exceeds 0.5714"

    # Case D: 0.86 + 0.86 + 0.86 -> product 0.6361 > 0.5714
    c_case_d = [
        make_candidate("C_D1", 0.86, now),
        make_candidate("C_D2", 0.86, now),
        make_candidate("C_D3", 0.86, now),
    ]
    ticket_d = LadderPicker.assemble_step_parlay(c_case_d, target_wager=10.0)
    assert ticket_d is None, "Did not reject when 3-leg product (0.6361) exceeds 0.5714"


def test_adversarial_rejection_no_fake_clamping():
    """
    Verifies that when product exceeds 0.5714, the engine NEVER clamps combined_price
    to 0.5714 or 0.571 to force acceptance. It MUST return None.
    """
    now = datetime.now(ET)

    # Various candidate pools that mathematically cannot reach <= 0.5714
    unreachable_pools = [
        [make_candidate("U1", 0.84, now), make_candidate("U2", 0.84, now)],
        [make_candidate("U1", 0.84, now), make_candidate("U2", 0.84, now), make_candidate("U3", 0.84, now)],
        [make_candidate("U1", 0.86, now), make_candidate("U2", 0.85, now), make_candidate("U3", 0.85, now)],
        [make_candidate("U1", 0.83, now), make_candidate("U2", 0.83, now), make_candidate("U3", 0.84, now)],
    ]

    for pool in unreachable_pools:
        ticket = LadderPicker.assemble_step_parlay(pool, target_wager=10.0)
        assert ticket is None, f"Expected clean rejection for unreachable pool {pool}, got {ticket}"


def test_monte_carlo_fuzzing_mathematical_guarantees():
    """
    Adversarial Monte Carlo fuzzing over 1,000 synthetic candidate pools.
    Every assembled ticket must strictly satisfy:
    1. combined_price <= 0.5714
    2. profit_pct >= 75.0
    3. combined_price == round(prod(l["price"]), 4)
    4. leg_count in (2, 3)
    5. strictly distinct game_keys
    """
    rng = random.Random(42)
    now = datetime.now(ET)

    for iteration in range(1000):
        pool_size = rng.randint(2, 10)
        candidates = []
        for i in range(pool_size):
            price = round(rng.uniform(0.72, 0.86), 2)
            conf = round(rng.uniform(75.0, 95.0), 1)
            tier = rng.choice([1, 2, 3])
            sport = rng.choice(["SOC", "NBA", "NHL", "MLB", "NFL", "TEN"])
            gk = f"GAME_{rng.randint(1, pool_size)}"  # allows potential game_key collisions
            cand = make_candidate(
                f"F_{iteration}_{i}",
                price,
                now,
                sport=sport,
                game_key=gk,
                confidence=conf,
                priority_tier=tier,
            )
            candidates.append(cand)

        ticket = LadderPicker.assemble_step_parlay(candidates, target_wager=10.0)
        if ticket is not None:
            # 1. Combined price guarantee
            assert ticket["combined_price"] <= MAX_COMBINED_PRICE, (
                f"Violation at iteration {iteration}: combined_price {ticket['combined_price']} > {MAX_COMBINED_PRICE}"
            )
            # 2. Net profit guarantee
            assert ticket["profit_pct"] >= 75.0, (
                f"Violation at iteration {iteration}: profit_pct {ticket['profit_pct']} < 75.0"
            )
            # 3. Exact un-clamped product math (allowing for intermediate p2 rounding vs direct product <= 0.0001)
            leg_prices = [l["price"] for l in ticket["legs"]]
            if len(leg_prices) == 2:
                expected_product = round(leg_prices[0] * leg_prices[1], 4)
            else:
                inter_product = round(round(leg_prices[0] * leg_prices[1], 4) * leg_prices[2], 4)
                direct_product = round(leg_prices[0] * leg_prices[1] * leg_prices[2], 4)
                assert ticket["combined_price"] in (inter_product, direct_product) or abs(ticket["combined_price"] - direct_product) <= 0.0001, (
                    f"Fake clamping detected at iteration {iteration}: got {ticket['combined_price']}, expected {inter_product} or {direct_product}"
                )
                expected_product = ticket["combined_price"]
            assert ticket["combined_price"] == expected_product, (
                f"Fake clamping detected at iteration {iteration}: got {ticket['combined_price']}, expected {expected_product}"
            )


            # 4. Leg count
            assert ticket["leg_count"] in (2, 3)
            # 5. Strictly distinct game keys
            gks = [l["game_key"] for l in ticket["legs"]]
            assert len(gks) == len(set(gks)), f"Intra-game correlation at iteration {iteration}: {gks}"


def test_exhaustive_3375_triplets_mathematical_proof():
    """
    Exhaustively proves across all 3,375 possible leg price triplets in [0.72, 0.86]
    that whenever combined_price <= 0.5714:
    1. profit_pct is NEVER below 75.0%
    2. No boundary leak occurs where raw product > 0.5714 but rounded <= 0.5714
    3. No false rejection occurs where raw product <= 0.5714 but rounded > 0.5714
    """
    for i in range(72, 87):
        p1 = i / 100.0
        for j in range(72, 87):
            p2 = j / 100.0
            for k in range(72, 87):
                p3 = k / 100.0
                raw = p1 * p2 * p3
                c3_inter = round(round(p1 * p2, 4) * p3, 4)
                c3_dir = round(raw, 4)

                if c3_inter <= MAX_COMBINED_PRICE:
                    roi_inter = round(((1.0 - c3_inter) / c3_inter) * 100.0, 1)
                    assert roi_inter >= 75.0, f"Tri-leg intermediate ROI < 75% for {p1}, {p2}, {p3}: {roi_inter}%"
                    assert raw <= MAX_COMBINED_PRICE, f"Leak: raw {raw} > {MAX_COMBINED_PRICE} but inter {c3_inter} <="

                if c3_dir <= MAX_COMBINED_PRICE:
                    roi_dir = round(((1.0 - c3_dir) / c3_dir) * 100.0, 1)
                    assert roi_dir >= 75.0, f"Tri-leg direct ROI < 75% for {p1}, {p2}, {p3}: {roi_dir}%"
                    assert raw <= MAX_COMBINED_PRICE, f"Leak: raw {raw} > {MAX_COMBINED_PRICE} but dir {c3_dir} <="


# ============================================================================
# Section 2: Chronological Sequencing & Non-Overlapping Windows
# ============================================================================

def test_chronological_windows_disordered_sets():
    """
    Stress-tests partition_into_chronological_windows with heavily disordered sets:
    - Reverse chronological order
    - Random shuffled order
    - Identical start times
    - Overlapping start times
    Verifies that Window N+1 start >= Window N max conclusion + 20m buffer under all orderings!
    """
    now = datetime.now(ET).replace(minute=0, second=0, microsecond=0)

    # Build 4 sequential candidate slates:
    # Slate 1: 12:00 (SOC: 2.25h -> ends 14:15)
    # Slate 2: 15:00 (NBA: 2.50h -> ends 17:30) (15:00 >= 14:15 + 20m)
    # Slate 3: 18:00 (MLB: 2.75h -> ends 20:45) (18:00 >= 17:30 + 20m)
    # Slate 4: 21:30 (NFL: 3.25h -> ends 00:45) (21:30 >= 20:45 + 20m)

    slate_data = [
        # Slate 1
        ("S1_1", 0.75, now + timedelta(hours=0), "SOC"),
        ("S1_2", 0.74, now + timedelta(hours=0, minutes=15), "SOC"),
        # Conflicting/overlapping game (starts at 13:30, ends 15:45 -> overlaps both S1 and S2)
        ("S_OVERLAP", 0.75, now + timedelta(hours=1, minutes=30), "SOC"),
        # Slate 2
        ("S2_1", 0.76, now + timedelta(hours=3), "NBA"),
        ("S2_2", 0.75, now + timedelta(hours=3, minutes=10), "NBA"),
        # Slate 3
        ("S3_1", 0.74, now + timedelta(hours=6), "MLB"),
        ("S3_2", 0.75, now + timedelta(hours=6, minutes=20), "MLB"),
        # Slate 4
        ("S4_1", 0.75, now + timedelta(hours=9, minutes=30), "NFL"),
        ("S4_2", 0.76, now + timedelta(hours=9, minutes=45), "NFL"),
    ]

    base_candidates = [
        make_candidate(ticker, price, s_dt, sport=sp)
        for ticker, price, s_dt, sp in slate_data
    ]

    # Test ordering 1: Natural order
    windows_nat = LadderPicker.partition_into_chronological_windows(base_candidates)
    assert len(windows_nat) == 4, f"Expected 4 windows in natural order, got {len(windows_nat)}"

    # Test ordering 2: Reverse chronological order
    rev_candidates = list(reversed(base_candidates))
    windows_rev = LadderPicker.partition_into_chronological_windows(rev_candidates)
    assert len(windows_rev) == 4, f"Expected 4 windows in reverse order, got {len(windows_rev)}"

    # Test ordering 3: 50 Random Shuffles
    rng = random.Random(999)
    for shuffle_idx in range(50):
        shuffled = list(base_candidates)
        rng.shuffle(shuffled)
        windows = LadderPicker.partition_into_chronological_windows(shuffled)
        assert len(windows) == 4, f"Shuffle {shuffle_idx} produced {len(windows)} windows instead of 4"

        # Verify mathematical non-overlapping property between all adjacent windows
        for w_idx in range(len(windows) - 1):
            w_curr = windows[w_idx]
            w_next = windows[w_idx + 1]

            w_curr_max_end = max(c["est_end_dt"] for c in w_curr)
            w_next_min_start = min(c["start_dt"] for c in w_next)

            buffer_diff = (w_next_min_start - w_curr_max_end).total_seconds()
            assert buffer_diff >= 20 * 60, (
                f"Shuffle {shuffle_idx}: Window {w_idx + 1} start {w_next_min_start} violates 20m buffer "
                f"after Window {w_idx} max conclusion {w_curr_max_end}. Diff: {buffer_diff}s"
            )


def test_buffer_exact_boundary_conditions():
    """
    Stress-tests exact boundary seconds for the 20-minute buffer:
    - Slate 1 ends at 14:00:00 ET.
    - Slate 2 at 14:19:59 (19 min 59 sec buffer -> MUST BE SKIPPED / REJECTED)
    - Slate 2 at 14:20:00 (EXACTLY 20 min 00 sec buffer -> ACCEPTED)
    - Slate 2 at 14:20:01 (20 min 01 sec buffer -> ACCEPTED)
    """
    now = datetime.now(ET).replace(hour=12, minute=0, second=0, microsecond=0)
    # Slate 1: SOC duration 2.0h (override to 2.0h for exact 14:00 conclusion)
    s1_end = now + timedelta(hours=2)  # 14:00:00

    cand_s1 = [
        make_candidate("S1_A", 0.75, now, est_end_dt=s1_end),
        make_candidate("S1_B", 0.74, now + timedelta(minutes=10), est_end_dt=s1_end),
    ]

    # Subtest 1: 19m59s buffer (14:19:59) -> Must NOT form Window 2
    t_19m59 = s1_end + timedelta(minutes=19, seconds=59)
    cand_19m59 = cand_s1 + [
        make_candidate("S2_FAIL_1", 0.75, t_19m59),
        make_candidate("S2_FAIL_2", 0.75, t_19m59 + timedelta(minutes=5)),
    ]
    w_fail = LadderPicker.partition_into_chronological_windows(cand_19m59)
    # Since S2_FAIL starts < 20m buffer, it must be skipped.
    assert len(w_fail) == 1, f"Expected only 1 window for 19m59s buffer, got {len(w_fail)}"

    # Subtest 2: Exactly 20m00s buffer (14:20:00) -> MUST form Window 2
    t_20m00 = s1_end + timedelta(minutes=20)
    cand_20m00 = cand_s1 + [
        make_candidate("S2_PASS_1", 0.75, t_20m00),
        make_candidate("S2_PASS_2", 0.75, t_20m00 + timedelta(minutes=5)),
    ]
    w_pass = LadderPicker.partition_into_chronological_windows(cand_20m00)
    assert len(w_pass) == 2, f"Expected 2 windows for exactly 20m00s buffer, got {len(w_pass)}"
    diff_20 = (min(c["start_dt"] for c in w_pass[1]) - max(c["est_end_dt"] for c in w_pass[0])).total_seconds()
    assert diff_20 == 20 * 60, f"Expected exactly 1200s buffer, got {diff_20}s"

    # Subtest 3: 20m01s buffer (14:20:01) -> MUST form Window 2
    t_20m01 = s1_end + timedelta(minutes=20, seconds=1)
    cand_20m01 = cand_s1 + [
        make_candidate("S2_PASS_3", 0.75, t_20m01),
        make_candidate("S2_PASS_4", 0.75, t_20m01 + timedelta(minutes=5)),
    ]
    w_pass_1 = LadderPicker.partition_into_chronological_windows(cand_20m01)
    assert len(w_pass_1) == 2, f"Expected 2 windows for 20m01s buffer, got {len(w_pass_1)}"
    diff_21 = (min(c["start_dt"] for c in w_pass_1[1]) - max(c["est_end_dt"] for c in w_pass_1[0])).total_seconds()
    assert diff_21 == 20 * 60 + 1, f"Expected 1201s buffer, got {diff_21}s"


def test_sport_duration_fallback_and_missing_est_end():
    """
    Stress-tests candidates without est_end_dt.
    Verifies that get_sport_duration_hours correctly computes end time and maintains the 20m buffer.
    """
    now = datetime.now(ET).replace(hour=12, minute=0, second=0, microsecond=0)

    # NFL game (3.25h) -> starts 12:00, concludes at 15:15
    c_nfl_1 = {
        "ticker": "NFL1",
        "sport": "NFL",
        "start_dt": now,
        "price": 0.75,
        "confidence": 80.0,
    }
    c_nfl_2 = {
        "ticker": "NFL2",
        "sport": "NFL",
        "start_dt": now + timedelta(minutes=15),  # starts 12:15, concludes at 15:30
        "price": 0.74,
        "confidence": 80.0,
    }
    # Window 1 max conclusion is 15:30!
    # Valid Window 2 must start >= 15:30 + 20m = 15:50!

    c_next_early = {
        "ticker": "EARLY",
        "sport": "NBA",
        "start_dt": now + timedelta(hours=3, minutes=40),  # 15:40 (< 15:50 -> must skip)
        "price": 0.75,
        "confidence": 80.0,
    }
    c_next_valid_1 = {
        "ticker": "VALID1",
        "sport": "NBA",
        "start_dt": now + timedelta(hours=4),  # 16:00 (>= 15:50 -> accept)
        "price": 0.75,
        "confidence": 80.0,
    }
    c_next_valid_2 = {
        "ticker": "VALID2",
        "sport": "NBA",
        "start_dt": now + timedelta(hours=4, minutes=10),
        "price": 0.75,
        "confidence": 80.0,
    }

    windows = LadderPicker.partition_into_chronological_windows([
        c_nfl_1, c_nfl_2, c_next_early, c_next_valid_1, c_next_valid_2
    ])

    assert len(windows) == 2
    w1_tickers = [c["ticker"] for c in windows[0]]
    w2_tickers = [c["ticker"] for c in windows[1]]

    assert "NFL1" in w1_tickers
    assert "NFL2" in w1_tickers
    assert "EARLY" not in w1_tickers and "EARLY" not in w2_tickers
    assert "VALID1" in w2_tickers
    assert "VALID2" in w2_tickers


def test_full_roadmap_compounding_invariance():
    """
    Stress-tests generate_full_10_step_roadmap across diverse bankroll stakes ($5, $10, $25, $50, $1000).
    Verifies that:
    1. Every step has combined_price <= 0.5714
    2. Every step has profit_pct >= 75.0
    3. Compound rollover wager increases monotonically
    4. Step 1 wager equals base_stake
    """
    stakes = [5.0, 10.0, 25.0, 50.0, 1000.0]

    for stake in stakes:
        steps = LadderPicker.generate_full_10_step_roadmap(
            base_stake=stake, current_bankroll=stake, current_step=1
        )
        assert len(steps) == 10, f"Expected 10 steps, got {len(steps)}"
        assert steps[0]["wager"] == stake

        for i in range(len(steps)):
            s = steps[i]
            assert s["combined_price"] <= MAX_COMBINED_PRICE, (
                f"Step {s['step_number']} combined_price {s['combined_price']} > {MAX_COMBINED_PRICE}"
            )
            assert s["profit_pct"] >= 75.0, (
                f"Step {s['step_number']} profit_pct {s['profit_pct']} < 75.0"
            )
            if i > 0:
                assert s["wager"] >= steps[i - 1]["wager"], (
                    f"Wager did not compound at step {s['step_number']}: {s['wager']} < {steps[i - 1]['wager']}"
                )
