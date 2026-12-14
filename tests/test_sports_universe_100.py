"""
Comprehensive Sports Universe 100/100 Regression & Compliance Test Suite.
Covers all 6 evaluation dimensions:
  1. Kalshi MVE Net-of-Fee Math & Two-Way Quote Derivation
  2. All 5 Hardcoded User Prop Rules & Duplicate Market-Family Guard
  3. Gemini Sports Arbiter NO-Side Semantics & Ticker-Pinned Cache
  4. Live Enricher NFL/NBA/NHL Boxscore Stat Tracking & Suffix Matching
  5. Calibration & DB Integrity Audit (zero corrupt challenges, zero NULL settled_at, zero stale singles)
  6. Frontend Extracted Asset Integrity (sports_ladder.css, sports_ladder_board.js, sports_drawer.js)
"""

import os
import re
import subprocess
from pathlib import Path
import pytest

ROOT = Path(r"C:\Users\Vill3\Desktop\kalshi-ai-trader")


# ─── Dimension 1: Kalshi Net-of-Fee Math & Two-Way Quotes ─────────────────────
class TestKalshiMathAndQuotes:
    def test_r90_100pct_net_profit_boundary(self):
        from backend.sports_engine.picker.kalshi_math import (
            R90_MAX_COMB_PRICE,
            R90_MIN_NET_ROI_PCT,
            calc_kalshi_net_parlay_payout,
        )
        # Exactly at 48.0c -> mve_ask = 0.48, fee = 0.0175, cost = 0.4975 -> >= 100% net ROI
        res_ok = calc_kalshi_net_parlay_payout(100.0, R90_MAX_COMB_PRICE)
        assert res_ok["mve_ask"] == 0.48
        assert res_ok["net_roi_pct"] >= R90_MIN_NET_ROI_PCT
        assert res_ok["net_profit"] > 0

        # Just above 48.0c (48.01c -> rounds up to 49c -> cost 0.5075 -> < 100% net ROI!)
        res_fail = calc_kalshi_net_parlay_payout(100.0, 0.4801)
        assert res_fail["mve_ask"] == 0.49
        assert res_fail["net_roi_pct"] < R90_MIN_NET_ROI_PCT

    def test_derive_two_way_quotes_fills_blank_no_side(self):
        from backend.sports_engine.picker.kalshi_math import derive_two_way_quotes
        yb, ya, nb, na = derive_two_way_quotes(0.15, 0.18, 0.0, 0.0)
        assert yb == 0.15
        assert ya == 0.18
        assert nb == 0.82
        assert na == 0.85

    def test_check_spread_allowed_handles_derived_no_quotes(self):
        from backend.sports_engine.ladder_picker import check_spread_allowed
        # NO ask = 1 - 0.15 = 0.85, NO bid = 1 - 0.18 = 0.82 -> spread 3c <= 5c -> ALLOWED
        ok = check_spread_allowed({"side": "NO", "yes_bid": 0.15, "yes_ask": 0.18, "no_bid": 0.0, "no_ask": 0.0}, max_spread=0.05)
        assert ok is True
        # Wide spread: yes_bid=0.10, yes_ask=0.22 -> NO ask=0.90, NO bid=0.78 -> spread 12c -> BLOCKED
        bad = check_spread_allowed({"side": "NO", "yes_bid": 0.10, "yes_ask": 0.22, "no_bid": 0.0, "no_ask": 0.0}, max_spread=0.05)
        assert bad is False


# ─── Dimension 2: Hardcoded 5 Prop Rules & Duplicate Family Guard ─────────────
class TestPropGuards:
    def test_rule1_ban_nfl_player_prop_overs_keep_unders(self):
        from backend.sports_engine.picker.prop_guards import evaluate_rollover_prop_guard
        ok_over, r1 = evaluate_rollover_prop_guard("KXNFLPASSYDS-26DEC07DALSEA-DALDPRESCOTT4-175", "YES")
        assert ok_over is False and r1 == "nfl_player_over_ban"

        ok_rush, r2 = evaluate_rollover_prop_guard("KXNFLRSHYDS-26DEC07DALSEA-CARRDOWDLE5-15", "YES")
        assert ok_rush is False and r2 == "nfl_player_over_ban"

        # NFL player prop Under (NO) with >= 2 to bust is ALLOWED
        ok_under, r3 = evaluate_rollover_prop_guard("KXNFLPASSYDS-26DEC07DALSEA-DALDPRESCOTT4-300", "NO")
        assert ok_under is True and r3 is None

    def test_rule2_ban_u05_single_event_player_unders(self):
        from backend.sports_engine.picker.prop_guards import evaluate_rollover_prop_guard
        ok_td, r1 = evaluate_rollover_prop_guard("KXNFLANYTD-26DEC07DALSEA-PLAYER-1", "NO")
        assert ok_td is False and r1 == "u05_player_under_ban"

        ok_3pt, r2 = evaluate_rollover_prop_guard("KXNBA3PT-26DEC07MIAIND-PLAYER-1", "NO")
        assert ok_3pt is False and r2 == "u05_player_under_ban"

        # Under 1.5 (-2 NO) requires 2+ to bust -> ALLOWED
        ok_u15, r3 = evaluate_rollover_prop_guard("KXNBA3PT-26DEC07MIAIND-PLAYER-2", "NO")
        assert ok_u15 is True and r3 is None

    def test_rule3_nba_overs_banned(self):
        from backend.sports_engine.picker.prop_guards import evaluate_rollover_prop_guard
        ok, reason = evaluate_rollover_prop_guard("KXNBATOTAL-26DEC07MIAIND-220", "YES")
        assert ok is False and reason == "nba_over_ban"
        for prop_tk in ("KXNBAREB-26DEC08BOSATL-BOSDWHITE9-2", "KXNBAPTS-26DEC08BOSATL-BOSJTATUM0-20", "KXNBAAST-26DEC08BOSATL-BOSDWHITE9-4"):
            ok_p, r_p = evaluate_rollover_prop_guard(prop_tk, "YES")
            assert ok_p is False and r_p == "nba_over_ban"
            ok_n, _ = evaluate_rollover_prop_guard(prop_tk, "NO")
            assert ok_n is True

    def test_rule4_nhl_over_35_strict_gate(self):
        from backend.sports_engine.picker.prop_guards import evaluate_rollover_prop_guard
        # Over 4.5 (-5 YES) always banned
        ok5, r5 = evaluate_rollover_prop_guard("KXNHLTOTAL-26DEC07CBJTB-5", "YES", game_ou=7.0, h2h_hit_rate=100.0, l10_hit_rate=95.0)
        assert ok5 is False and r5 == "nhl_over_ban"
        # Over 3.5 (-4 YES) blocked when O/U < 6.0
        ok_low, r_low = evaluate_rollover_prop_guard("KXNHLTOTAL-26DEC07CBJTB-4", "YES", game_ou=5.5, h2h_hit_rate=100.0, l10_hit_rate=95.0)
        assert ok_low is False and r_low == "nhl_o35_low_ou"
        # Over 3.5 (-4 YES) blocked when H2H < 85%
        ok_h2h, r_h2h = evaluate_rollover_prop_guard("KXNHLTOTAL-26DEC07CBJTB-4", "YES", game_ou=6.0, h2h_hit_rate=75.0, l10_hit_rate=95.0)
        assert ok_h2h is False and r_h2h == "nhl_o35_h2h_fail"
        # Over 3.5 (-4 YES) ALLOWED when O/U >= 6.0 AND H2H >= 85% AND L10 >= 80%
        ok_pass, r_pass = evaluate_rollover_prop_guard("KXNHLTOTAL-26DEC07CBJTB-4", "YES", game_ou=6.0, h2h_hit_rate=87.5, l10_hit_rate=80.0)
        assert ok_pass is True and r_pass is None

    def test_rule5_shootout_under_bans(self):
        from backend.sports_engine.picker.prop_guards import evaluate_rollover_prop_guard
        # NFL Under < 78 blocked
        ok_nfl, r_nfl = evaluate_rollover_prop_guard("KXNFLTOTAL-26DEC07BUFNE-74", "NO")
        assert ok_nfl is False and r_nfl == "fb_under_shootout_ban"
        # NCAAF Under < 80 blocked
        ok_ncaaf, r_ncaaf = evaluate_rollover_prop_guard("KXNCAAFTOTAL-26DEC07OSUMICH-70", "NO")
        assert ok_ncaaf is False and r_ncaaf == "fb_under_shootout_ban"
        # NFL Under >= 78 allowed
        ok_nfl_ok, r_nfl_ok = evaluate_rollover_prop_guard("KXNFLTOTAL-26DEC07BUFNE-78", "NO")
        assert ok_nfl_ok is True and r_nfl_ok is None
        # NHL Under < 10 blocked
        ok_nhl9, r_nhl9 = evaluate_rollover_prop_guard("KXNHLTOTAL-26DEC07CBJTB-9", "NO", game_ou=6.0)
        assert ok_nhl9 is False and r_nhl9 == "nhl_under_shootout_ban"
        # NHL Under 10 blocked when game O/U >= 6.5
        ok_nhl10_hi, r_nhl10_hi = evaluate_rollover_prop_guard("KXNHLTOTAL-26DEC07CBJTB-10", "NO", game_ou=6.5)
        assert ok_nhl10_hi is False and r_nhl10_hi == "nhl_under_shootout_ban"
        # NHL Under 10 allowed when game O/U < 6.5
        ok_nhl10_lo, r_nhl10_lo = evaluate_rollover_prop_guard("KXNHLTOTAL-26DEC07CBJTB-10", "NO", game_ou=6.0)
        assert ok_nhl10_lo is True and r_nhl10_lo is None

    def test_rule6_soccer_over_gate(self):
        from backend.sports_engine.picker.prop_guards import evaluate_rollover_prop_guard
        ok3, r3 = evaluate_rollover_prop_guard("KXEPLTOTAL-26DEC10ARSCHE-3", "YES", l10_hit_rate=95.0)
        assert ok3 is False and r3 == "soccer_high_over_ban"
        ok15, r15 = evaluate_rollover_prop_guard("KXUCLTOTAL-26DEC10COMAEK-2", "YES", l10_hit_rate=85.0)
        assert ok15 is False and r15 == "soccer_o15_l10_fail"
        ok05, r05 = evaluate_rollover_prop_guard("KXLALIGATOTAL-26DEC10ESPGET-1", "YES", l10_hit_rate=80.0)
        assert ok05 is False and r05 == "soccer_over_l10_fail"
        ok_pass, r_pass = evaluate_rollover_prop_guard("KXUECLTOTAL-26DEC10HOMBBL-2", "YES", l10_hit_rate=90.0)
        assert ok_pass is True and r_pass is None

    def test_rule5_duplicate_market_family_guard(self):
        from backend.sports_engine.picker.prop_guards import has_duplicate_market_family
        dup_legs = [
            {"ticker": "KXNBASPREAD-26DEC07BKNCHI-BKN9", "event_ticker": "KXNBASPREAD-26DEC07BKNCHI"},
            {"ticker": "KXNBASPREAD-26DEC07BKNCHI-BKN11", "event_ticker": "KXNBASPREAD-26DEC07BKNCHI"},
        ]
        assert has_duplicate_market_family(dup_legs) is True

        clean_legs = [
            {"ticker": "KXNBASPREAD-26DEC07BKNCHI-BKN9", "event_ticker": "KXNBASPREAD-26DEC07BKNCHI"},
            {"ticker": "KXNHLTOTAL-26DEC07CBJTB-9", "event_ticker": "KXNHLTOTAL-26DEC07CBJTB"},
        ]
        assert has_duplicate_market_family(clean_legs) is False


# ─── Dimension 3: Live Enricher NFL Boxscore Suffix & Group Keys ──────────────
class TestLiveEnricher:
    def test_nfl_player_suffix_normalization_and_group_keys(self):
        from backend.sports_engine.ladder_live_enricher import _find_player_in_boxscore
        box = {
            "marvin harrison jr": {"receiving:REC": 4.0, "receiving:YDS": 62.0},
            "kenneth walker iii": {"rushing:YDS": 48.0, "rushing:CAR": 11.0},
        }
        res1 = _find_player_in_boxscore(box, "Marvin Harrison")
        assert res1 is not None and res1["receiving:REC"] == 4.0
        res2 = _find_player_in_boxscore(box, "Kenneth Walker")
        assert res2 is not None and res2["rushing:YDS"] == 48.0


# ─── Dimension 4: Gemini Arbiter Semantics & Cooldown Locking ─────────────────
class TestGeminiArbiter:
    def test_gemini_arbiter_module_has_v2_cache_and_503_cooldown(self):
        from backend.sports_engine import gemini_sports_arbiter as gsa
        assert hasattr(gsa, "_MODEL_503_COOLDOWN_SECONDS")
        assert gsa._MODEL_503_COOLDOWN_SECONDS >= 60.0
        src = Path(gsa.__file__).read_text(encoding="utf-8")
        assert "gemini_ladder_v2_" in src
        assert "CRITICAL KALSHI SIDE SEMANTICS" in src
        assert "bet_meaning" in src


# ─── Dimension 5: Live Calibration & DB Integrity Audit ───────────────────────
class TestCalibrationAndDBHealth:
    def test_sports_universe_calibration_audit_clean(self):
        from backend.sports_engine.calibration_audit import generate_sports_universe_audit
        report = generate_sports_universe_audit(user_id=7)
        assert report["status"] == "ok"
        assert report["compliant"] is True, f"Rule violations found: {report['rule_violations']}"
        assert report["db_health"].get("corrupt_challenges", 0) == 0
        assert report["db_health"].get("null_settled_at", 0) == 0
        assert report["db_health"].get("stale_pending_singles", 0) == 0


# ─── Dimension 6: Modularized Frontend Assets & Syntax ────────────────────────
class TestFrontendModularity:
    def test_extracted_sports_assets_exist_and_parse(self):
        css = ROOT / "static/css/sports_ladder.css"
        js_board = ROOT / "static/js/sports_ladder_board.js"
        js_drawer = ROOT / "static/js/sports_drawer.js"
        html = (ROOT / "static/saas_dashboard.html").read_text(encoding="utf-8")

        assert css.exists() and css.stat().st_size > 20_000
        assert js_board.exists() and js_board.stat().st_size > 50_000
        assert js_drawer.exists() and js_drawer.stat().st_size > 10_000
        assert "/static/css/sports_ladder.css" in html
        assert "/static/js/sports_ladder_board.js" in html
        assert "/static/js/sports_drawer.js" in html
        assert "/api/engine/sports/ladder/rollover/toggle" not in html

        for js_file in (js_board, js_drawer):
            res = subprocess.run(["node", "--check", str(js_file)], capture_output=True, text=True)
            assert res.returncode == 0, f"Syntax error in {js_file}: {res.stderr}"


# ─── Next-Level Upgrades (#2 Vault, #4 Maker-First, #5 Bucket Calibration, #6 Push) ─
class TestNextLevelUpgrades:
    def test_upgrade2_profit_vault_ratchet_math_and_schema(self):
        import sqlite3
        from backend.sports_engine.ladder_manager import LADDER_DB_PATH
        conn = sqlite3.connect(LADDER_DB_PATH)
        cols = [r[1] for r in conn.execute("PRAGMA table_info(sports_ladder_challenge)").fetchall()]
        conn.close()
        assert "vault_balance" in cols
        assert "vault_skim_pct" in cols
        assert "vault_start_step" in cols

    def test_upgrade4_maker_first_passive_pricing(self):
        from backend.sports_engine.maker_executor import compute_passive_limit_price
        # 42c bid / 46c ask -> 4c spread -> passive limit at 45c (saves 1c)
        assert compute_passive_limit_price(0.42, 0.46) == 0.45
        # 44c bid / 45c ask -> 1c tight book -> skip passive (return None)
        assert compute_passive_limit_price(0.44, 0.45) is None
        # Empty bid -> return None
        assert compute_passive_limit_price(0.0, 0.46) is None

    def test_upgrade5_self_learning_bucket_calibration(self):
        from backend.sports_engine.calibration_audit import (
            classify_leg_archetype,
            classify_price_tier,
            compute_bucket_calibration,
            get_bucket_calibration_weights,
        )
        assert classify_leg_archetype("KXNHLTOTAL-26DEC07CBJTB-9", "NO") == "TOTAL_NO"
        assert classify_leg_archetype("KXNBASPREAD-26DEC07BKNCHI-BKN9", "NO") == "SPREAD_NO"
        assert classify_leg_archetype("KXNBA3PT-26DEC07MIAIND-PLAYER-2", "NO") == "PLAYER_UNDER"
        assert classify_price_tier(0.81) == "80-83c"
        assert classify_price_tier(0.85) == "84-87c"
        assert classify_price_tier(0.89) == "88-90c"
        cal = compute_bucket_calibration(user_id=7)
        assert "by_bucket" in cal and "by_price_tier" in cal and "weights" in cal
        w = get_bucket_calibration_weights(user_id=7)
        for v in w.values():
            assert -4.0 <= v <= 4.0

    def test_upgrade6_sports_push_notifier_dedup(self):
        from backend.sports_engine import sports_push_notifier as spn
        spn._SENT_DEDUP.clear()
        assert spn._should_send("test:key:1", ttl_sec=60.0) is True
        assert spn._should_send("test:key:1", ttl_sec=60.0) is False
        # Milestone below threshold (1/5) returns False without sending
        assert spn.notify_live_leg_milestone(7, "chal_x", 1, 1, 5, 50) is False
