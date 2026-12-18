"""
Tests for the 3 Universal Multi-Sport God-Tier Research Upgrades:
  1. Universal Free ESPN Vegas Fair-Value Anchor (NFL, NBA, NHL, MLB, Soccer)
  2. Universal L3 vs Season Usage/Role-Spike Veto (NBA MIN, NHL TOI, NFL CAR/TGT, MLB AB)
  3. Universal Reverse-Steam Detector (all sports, including Tennis/Soccer/NBA/NHL/NFL)
"""

from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from backend.sports_engine.espn_sharp_anchor import (
    compute_fair_prob_from_vegas,
    evaluate_espn_sharp_fair_value,
)
from backend.sports_engine.espn_history_verifier import (
    _extract_player_stat_records,
    _verify_player_prop_gamelog,
)
from backend.sports_engine.compounder_step_researcher import CompounderStepResearcher

ET = ZoneInfo("America/New_York")


class TestEspnSharpFairValueAnchor:
    def test_nba_spread_no_fair_value_and_overpay_veto(self):
        fake_odds = {
            "WASBOS": {
                "home_abbr": "BOS",
                "away_abbr": "WAS",
                "home_name": "boston celtics",
                "away_name": "washington wizards",
                "spread_home": -10.5,
                "over_under": 225.5,
                "home_ml": -500,
                "away_ml": 380,
                "draw_ml": None,
                "details": "BOS -10.5",
            }
        }
        # Fair leg: WAS +10.5 underdog winning by 5+ is rare (~10% YES -> ~90% NO); 87c NO is +EV!
        good_leg = {"ticker": "KXNBASPREAD-26DEC14WASBOS-WAS5", "side": "NO", "price": 0.87, "sport": "NBA"}
        res_good = evaluate_espn_sharp_fair_value(good_leg, max_overpay_cents=5.0, odds_map_override=fake_odds)
        assert res_good["matched"] is True
        assert res_good["vetoed"] is False
        assert res_good["fair_prob"] >= 0.85

        # Trap leg: Asking 90c for BOS NOT to win by 10+ when Vegas says BOS -10.5 (~50% YES / ~50% NO!) -> huge -EV veto!
        bad_leg = {"ticker": "KXNBASPREAD-26DEC14WASBOS-BOS10", "side": "NO", "price": 0.90, "sport": "NBA"}
        res_bad = evaluate_espn_sharp_fair_value(bad_leg, max_overpay_cents=5.0, odds_map_override=fake_odds)
        assert res_bad["matched"] is True
        assert res_bad["vetoed"] is True
        assert "Negative EV vs Vegas" in (res_bad["reason"] or "")

    def test_soccer_three_way_moneyline_devig(self):
        fake_odds = {
            "MILNAP": {
                "home_abbr": "NAP",
                "away_abbr": "MIL",
                "home_name": "napoli",
                "away_name": "ac milan",
                "spread_home": -0.5,
                "over_under": 2.5,
                "home_ml": 120,
                "away_ml": 240,
                "draw_ml": 220,
                "details": "NAP -0.5",
            }
        }
        leg = {"ticker": "KXSERIEAGAME-26DEC14MILNAP-MIL", "side": "NO", "price": 0.72, "sport": "SERIEA"}
        res = evaluate_espn_sharp_fair_value(leg, max_overpay_cents=5.0, odds_map_override=fake_odds)
        assert res["matched"] is True
        assert res["vetoed"] is False
        assert 0.68 <= res["fair_prob"] <= 0.78

    def test_tennis_and_player_props_bypass_gracefully(self):
        tennis = {"ticker": "KXATPMATCH-26DEC14ALCSIN-ALC", "side": "YES", "price": 0.85, "sport": "TENNIS"}
        pprop = {"ticker": "KXNHLPTS-26DEC14FLAPHI-PHITZEGRAS46-2", "side": "NO", "price": 0.86, "sport": "NHLPTS"}
        assert evaluate_espn_sharp_fair_value(tennis)["vetoed"] is False
        assert evaluate_espn_sharp_fair_value(pprop)["vetoed"] is False


class TestUniversalL3UsageSpikeVeto:
    def _mock_gamelog(self, labels, rows):
        ev_meta = {}
        ev_list = []
        for i, stats in enumerate(rows):
            eid = f"e{i}"
            # Newest dates first
            dt = (datetime(2026, 12, 14) - timedelta(days=i * 2)).strftime("%Y-%m-%d")
            ev_meta[eid] = {"gameDate": dt, "atVs": "@"}
            ev_list.append({"eventId": eid, "stats": stats})
        return {
            "labels": labels,
            "events": ev_meta,
            "seasonTypes": [{"displayName": "Regular Season", "categories": [{"events": ev_list}]}],
        }

    def test_nba_minutes_spike_vetoes_under_despite_clean_l10(self):
        # 10/10 under 6.5 reb, BUT L3 minutes jumped to 35 min vs earlier 18 min (+40%+ spike!)
        rows = (
            [["36", "5"], ["35", "4"], ["34", "5"]]  # L3 starter promotion!
            + [["18", "3"]] * 7
        )
        glog = self._mock_gamelog(["MIN", "REB"], rows)
        leg = {"ticker": "KXNBAREB-26DEC14TORCHA-CHAGWILLIAMS2-7", "side": "NO", "price": 0.86, "line": "Grant Williams: 7+ rebounds"}
        with patch("backend.sports_engine.espn_history_verifier._lookup_espn_athlete_id", return_value="999"), \
             patch("backend.sports_engine.espn_history_verifier._espn_get_json", return_value=glog):
            res = _verify_player_prop_gamelog(leg, "basketball", "nba", 6.5, ladder_type="COMPOUNDER_100")
            assert res is not None
            assert res["passed"] is False
            assert res["l3_usage_spike_pct"] >= 18.0
            assert "L3 usage/role spike" in (res["veto_reason"] or "")

    def test_nhl_toi_spike_vetoes_under_and_steady_toi_passes(self):
        # NHL TOI jumped from 13:00 to 21:00 in L3
        spike_rows = [["21:30", "1"], ["20:30", "1"], ["21:00", "0"]] + [["13:00", "0"]] * 7
        glog_spike = self._mock_gamelog(["TOI", "PTS"], spike_rows)
        leg = {"ticker": "KXNHLPTS-26DEC14FLAPHI-PHITZEGRAS46-2", "side": "NO", "price": 0.86, "line": "Trevor Zegras: 2+ points"}
        with patch("backend.sports_engine.espn_history_verifier._lookup_espn_athlete_id", return_value="888"), \
             patch("backend.sports_engine.espn_history_verifier._espn_get_json", return_value=glog_spike):
            res = _verify_player_prop_gamelog(leg, "hockey", "nhl", 1.5, ladder_type="COMPOUNDER_100")
            assert res["passed"] is False
            assert "L3 usage/role spike" in (res["veto_reason"] or "")

        # Steady TOI (~15:00 all season) with cold L2 passes cleanly
        steady_rows = [["15:15", "0"], ["15:00", "1"], ["14:45", "0"]] + [["15:00", "0"]] * 7
        glog_steady = self._mock_gamelog(["TOI", "PTS"], steady_rows)
        with patch("backend.sports_engine.espn_history_verifier._lookup_espn_athlete_id", return_value="889"), \
             patch("backend.sports_engine.espn_history_verifier._espn_get_json", return_value=glog_steady):
            res2 = _verify_player_prop_gamelog(leg, "hockey", "nhl", 1.5, ladder_type="COMPOUNDER_100")
            assert res2["passed"] is True
            assert res2["l3_usage_spike_pct"] < 18.0

    def test_nhl_2_straight_games_hot_streak_hard_vetoed(self):
        # Regression: Dylan Larkin U1.5 Pts (10/10 under 1.5, steady TOI, BUT scored 1 pt in 3 straight games!)
        larkin_rows = [["18:30", "1"], ["18:20", "1"], ["18:10", "1"]] + [["18:00", "0"]] * 7
        glog_larkin = self._mock_gamelog(["TOI", "PTS"], larkin_rows)
        leg = {"ticker": "KXNHLPTS-26DEC14EDMMTL-MTLDLARKIN71-2", "side": "NO", "price": 0.86, "line": "Dylan Larkin: 2+ points"}
        with patch("backend.sports_engine.espn_history_verifier._lookup_espn_athlete_id", return_value="777"), \
             patch("backend.sports_engine.espn_history_verifier._espn_get_json", return_value=glog_larkin):
            res = _verify_player_prop_gamelog(leg, "hockey", "nhl", 1.5, ladder_type="COMPOUNDER_100")
            assert res["passed"] is False
            assert "Hot streak" in (res["veto_reason"] or "")

    def test_compounder_floor_strictly_85c(self):
        from backend.sports_engine.ladder_picker import LadderPicker
        cfg = LadderPicker.get_rollover_90_custom_config(user_id=7)
        assert cfg["min_leg_floor"] >= 0.85
        assert cfg["legs_per_step"] >= 3

    def test_nhl_u15_pts_and_ast_permanently_banned(self):
        from backend.sports_engine.picker.prop_guards import evaluate_rollover_prop_guard
        # U1.5 Pts (-2) and U1.5 Ast (-2) and U0.5 (-1) must be hard-banned
        for bad_tk in (
            "KXNHLPTS-26DEC14EDMMTL-MTLDLARKIN71-2",
            "KXNHLPTS-26DEC13TBSTL-TBGGONCALVES93-2",
            "KXNHLAST-26DEC11NYRDET-DETLRAYMOND23-2",
            "KXNHLAST-26DEC03DALSEA-SEAVDUNN29-1",
        ):
            ok, reason = evaluate_rollover_prop_guard(bad_tk, "NO")
            assert ok is False
            assert reason in ("nhl_u15_player_under_ban", "u05_player_under_ban")
        # U2.5+ (-3) remains allowed
        for good_tk in (
            "KXNHLPTS-26DEC11NYICAR-CARASVECHNIKOV37-3",
            "KXNHLAST-26DEC10EDMBUF-EDMCMCDAVID97-3",
        ):
            ok, reason = evaluate_rollover_prop_guard(good_tk, "NO")
            assert ok is True
            assert reason is None


class TestUniversalReverseSteamDetector:
    def test_reverse_steam_flags_5c_drop_in_monitor(self):
        from backend.sports_engine.ladder_executor import LadderExecutor
        future_start = (datetime.now(ET) + timedelta(minutes=45)).isoformat()
        chal = {"challenge_id": "test_chal", "current_bankroll": 10.0, "starting_stake": 10.0}
        step_rec = {
            "step_number": 1,
            "status": "PENDING",
            "wager": 10.0,
            "start_time": future_start,
            "legs": [{
                "ticker": "KXATPMATCH-26DEC14ALCSIN-ALC",
                "side": "YES",
                "price": 0.86,
                "staged_price": 0.86,
                "start_time": future_start,
                "step_locked": True,
            }],
        }
        LadderExecutor._last_pre_t15_monitor_ts.clear()
        with patch.object(LadderExecutor, "_fetch_live_quote", return_value={"ok": True, "status": "active", "ask": 0.80, "bid": 0.78, "spread": 0.02}), \
             patch("backend.sports_engine.ladder_executor.LadderManager.save_step"):
            LadderExecutor.monitor_and_refresh_pending_step(7, chal, step_rec, "COMPOUNDER_100")
            assert step_rec["legs"][0].get("reverse_steam_alert") is True
