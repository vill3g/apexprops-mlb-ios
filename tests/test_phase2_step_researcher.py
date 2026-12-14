"""
Phase 2 Automated Verification Suite:
Tests CompounderStepResearcher 5-stage pipeline, strict Compounder L10/H2H floors,
unified validator, Kalshi MVE combo pre-flight auto-pruning, and per-user dynamic caps.
"""

from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

from backend.sports_engine.compounder_step_researcher import (
    CompounderStepResearcher,
    _MVE_PREFLIGHT_CACHE,
    get_dynamic_compounder_caps,
    is_placeholder_legs,
)

ET = ZoneInfo("America/New_York")


def _future_iso(hours: float = 4.0) -> str:
    return (datetime.now(ET) + timedelta(hours=hours)).isoformat()


def _sample_leg(ticker: str, side: str = "NO", price: float = 0.92, sport: str = "SOCCER", matchup: str = "Team A @ Team B", line: str = "Team A -2.5"):
    return {
        "ticker": ticker,
        "event_ticker": ticker.rsplit("-", 1)[0],
        "side": side,
        "price": price,
        "sport": sport,
        "matchup": matchup,
        "team": line,
        "line": line,
        "start_time": _future_iso(4.0),
        "l10_hit_rate": 90.0,
        "historical_hit_rate": 90.0,
    }


class TestStage1AndUnifiedValidator:
    def test_date_code_11h_not_falsely_flagged_as_first_half(self):
        """Regression: -26DEC11HSVSCH must NOT trip the 1H half-prop guard, whereas KXSERIEA1HTOTAL MUST."""
        legs = [
            _sample_leg("KXBUNDESLIGASPREAD-26DEC11HSVSCH-HSV3", "NO", 0.92, "BUNDESLIGA", "Schalke @ Hamburg"),
            _sample_leg("KXBUNDESLIGATOTAL-26DEC11HSVSCH-1", "YES", 0.95, "BUNDESLIGA", "Schalke @ Hamburg", "Over 0.5"),
            _sample_leg("KXLIGUE1TOTAL-26DEC11AUXTFC-1", "YES", 0.94, "LIGUE1", "Toulouse @ Auxerre", "Over 0.5"),
            _sample_leg("KXSERIEASPREAD-26DEC11UDIFRO-FRO3", "NO", 0.92, "SERIEA", "Frosinone @ Udinese"),
            _sample_leg("KXLALIGATOTAL-26DEC11ELCSEV-1", "YES", 0.94, "LALIGA", "Sevilla @ Elche", "Over 0.5"),
            _sample_leg("KXLALIGASPREAD-26DEC11ELCSEV-SEV3", "NO", 0.90, "LALIGA", "Sevilla @ Elche"),
        ]
        cfg = {
            "legs_per_step": 6,
            "min_leg_floor": 0.90,
            "max_leg_ceiling": 0.95,
            "target_steps": 15,
            "guards": ["BAN_NBA_OVERS", "Q4_CLOCK_GUARD", "ALT_SPREADS_UNDERS", "NBA_NHL_MLB", "NFL_NCAAF", "SOCCER_9"],
        }
        with patch("backend.sports_engine.ladder_picker.LadderPicker.get_rollover_90_custom_config", return_value=cfg):
            res = CompounderStepResearcher.validate_compounder_step(
                legs=legs, user_id=7, wager=10.0, check_live_kalshi=False, check_l10_h2h=False
            )
            assert res["ok"] is True, res["failures"]

            # Real 1H prop MUST be rejected
            bad_legs = list(legs)
            bad_legs[0] = _sample_leg("KXSERIEA1HTOTAL-26DEC11UDIFRO-4", "NO", 0.94, "SERIEA", "Frosinone @ Udinese")
            res_bad = CompounderStepResearcher.validate_compounder_step(
                legs=bad_legs, user_id=7, wager=10.0, check_live_kalshi=False, check_l10_h2h=False
            )
            assert res_bad["ok"] is False
            assert any("period/half" in f for f in res_bad["failures"])

    def test_uefa_strict_one_leg_per_match_enforced(self):
        legs = [
            _sample_leg("KXUCLSPREAD-26DEC15ARSBAY-ARS3", "NO", 0.92, "UCL"),
            _sample_leg("KXUCLTOTAL-26DEC15ARSBAY-1", "YES", 0.94, "UCL", line="Over 0.5"),
            _sample_leg("KXEPLTOTAL-26DEC15MCICFC-1", "YES", 0.94, "EPL", line="Over 0.5"),
            _sample_leg("KXLALIGATOTAL-26DEC15BARRMA-1", "YES", 0.94, "LALIGA", line="Over 0.5"),
            _sample_leg("KXSERIEATOTAL-26DEC15INTMIL-1", "YES", 0.94, "SERIEA", line="Over 0.5"),
        ]
        cfg = {
            "legs_per_step": 5,
            "min_leg_floor": 0.90,
            "max_leg_ceiling": 0.95,
            "target_steps": 15,
            "guards": ["BAN_NBA_OVERS", "Q4_CLOCK_GUARD", "ALT_SPREADS_UNDERS", "NBA_NHL_MLB", "NFL_NCAAF", "SOCCER_9"],
        }
        with patch("backend.sports_engine.ladder_picker.LadderPicker.get_rollover_90_custom_config", return_value=cfg):
            res = CompounderStepResearcher.validate_compounder_step(
                legs=legs, user_id=7, wager=10.0, check_live_kalshi=False, check_l10_h2h=False
            )
            assert res["ok"] is False
            assert any("1 leg(s)/game cap" in f for f in res["failures"])

    def test_placeholder_cannot_pass_validator(self):
        ph = [{"ticker": "PLACEHOLDER-2026-12-12-W3", "placeholder": True, "side": "YES", "price": 0.93}]
        assert is_placeholder_legs(ph) is True
        res = CompounderStepResearcher.validate_compounder_step(ph, user_id=7, check_live_kalshi=False, check_l10_h2h=False)
        assert res["ok"] is False


class TestStage2DossierAndInjuries:
    def test_out_player_prop_vetoed_and_healthy_dossier_attached(self):
        out_prop = _sample_leg(
            "KXNHLPTS-26DEC11NYRDET-NYRARTEMI10-2",
            "NO",
            0.93,
            "NHL",
            "Rangers @ Red Wings",
            "Artemi Panarin 2+ Points",
        )
        keep, reason = CompounderStepResearcher.build_candidate_research_dossier(
            out_prop, out_players={"artemi panarin"}, cal_weights={"NHL:PLAYER_UNDER": 0.04}
        )
        assert keep is False
        assert "inactive/OUT" in (reason or "")

        healthy = _sample_leg(
            "KXNHLPTS-26DEC11NYRDET-DETLRAYMOND23-3",
            "NO",
            0.94,
            "NHL",
            "Rangers @ Red Wings",
            "Lucas Raymond 3+ Points",
        )
        healthy["shadow_ai_intel"] = {"home_goalie": "Talbot", "projected_xg_total": 5.8}
        keep2, reason2 = CompounderStepResearcher.build_candidate_research_dossier(
            healthy, out_players={"artemi panarin"}, cal_weights={"NHL:PLAYER_UNDER": 0.04}
        )
        assert keep2 is True and reason2 is None
        assert healthy["research_dossier"]["player_status"] == "ACTIVE_HEALTHY"
        assert healthy["research_dossier"]["goalie_context"]["home_goalie"] == "Talbot"
        assert healthy["research_dossier"]["calibration_weight"] == 0.04


class TestStage3StrictL10H2H:
    def test_synthetic_milestone_prop_and_failed_espn_rejected(self):
        cands = [
            _sample_leg("KXBUNDESLIGASPREAD-26DEC11HSVSCH-HSV3", "NO", 0.92, "BUNDESLIGA"),
            _sample_leg("KXNBAPTS-26DEC11SASBOS-PLAYER-20", "NO", 0.93, "NBA"),
            _sample_leg("KXLALIGATOTAL-26DEC11ELCSEV-1", "YES", 0.94, "LALIGA"),
        ]

        def _fake_verify(leg, ladder_type="COMPOUNDER_100"):
            tk = leg["ticker"]
            if "HSVSCH" in tk:
                return {"verified": True, "passed": True, "l10_hits": 19, "l10_total": 20, "l10_hit_rate": 95.0, "h2h_hits": 0, "h2h_total": 0, "h2h_hit_rate": None, "note": "L10: 19/20 (95%)"}
            if "SASBOS" in tk:
                return {"verified": True, "passed": True, "l10_hit_rate": 90.0, "note": "Milestone Player Prop: 90% baseline floor"}
            return {"verified": True, "passed": False, "l10_hit_rate": 65.0, "note": "L10: 13/20 (65%)"}

        with patch("backend.sports_engine.espn_history_verifier.verify_rollover_leg_history", side_effect=_fake_verify):
            out = CompounderStepResearcher.verify_compounder_l10_h2h(cands)
            assert len(out) == 1
            assert out[0]["ticker"] == "KXBUNDESLIGASPREAD-26DEC11HSVSCH-HSV3"
            assert out[0]["l10_hit_rate"] == 95.0


class TestStage5MvePreflight:
    def test_mve_preflight_prunes_rejected_leg_and_certifies_replacement(self):
        _MVE_PREFLIGHT_CACHE.clear()
        legs = [
            _sample_leg("KXSAUDIPLSPREAD-26DEC11ITJAAS-AAS3", "NO", 0.90, "SAUDIPL", "Al-Ittihad @ Al Ahli"),
            _sample_leg("KXBUNDESLIGASPREAD-26DEC11HSVSCH-HSV3", "NO", 0.92, "BUNDESLIGA", "Schalke @ Hamburg"),
            _sample_leg("KXLIGUE1TOTAL-26DEC11AUXTFC-1", "YES", 0.94, "LIGUE1", "Toulouse @ Auxerre"),
        ]
        backups = [
            _sample_leg("KXLALIGATOTAL-26DEC11ELCSEV-1", "YES", 0.94, "LALIGA", "Sevilla @ Elche"),
        ]

        mock_trader = MagicMock()
        mock_trader.is_authenticated.return_value = True

        def _fake_mve(collection_ticker, legs):
            tks = [l["market_ticker"] for l in legs]
            if any("SAUDIPL" in t for t in tks):
                return {"success": False, "error": "Market KXSAUDIPLSPREAD-26DEC11ITJAAS-AAS3 isn't available in combos right now"}
            return {"success": True, "market_ticker": "KXMVECROSSCATEGORY-TEST-CERTIFIED-123"}

        mock_trader.create_or_get_multivariate_market.side_effect = _fake_mve

        with patch.object(CompounderStepResearcher, "_get_mve_preflight_trader", return_value=mock_trader):
            res = CompounderStepResearcher.certify_kalshi_mve_preflight(legs=legs, user_id=7, fallback_pool=backups, max_retries=3)
            assert res["certified"] is True
            assert res["mve_combo_ticker"] == "KXMVECROSSCATEGORY-TEST-CERTIFIED-123"
            assert len(res["swaps"]) == 1
            assert "KXSAUDIPLSPREAD-26DEC11ITJAAS-AAS3 -> KXLALIGATOTAL-26DEC11ELCSEV-1" in res["swaps"][0]
            assert all(l["deploy_certified"] is True for l in res["legs"])


class TestDynamicCapsAlignment:
    def test_92c_6leg_dynamic_caps_do_not_trigger_false_drift(self):
        cfg = {"legs_per_step": 6, "min_leg_floor": 0.92, "max_leg_ceiling": 0.95, "target_steps": 20, "guards": []}
        with patch("backend.sports_engine.ladder_picker.LadderPicker.get_rollover_90_custom_config", return_value=cfg):
            caps = get_dynamic_compounder_caps(user_id=2, leg_count=6)
            assert caps["min_leg_floor"] == 0.92
            assert caps["max_leg_ceiling"] == 0.95
            # 0.93^6 = 0.6470 must be well inside dynamic comb_cap (~0.7498)
            assert caps["comb_cap"] >= 0.70
            assert 0.6536 <= caps["comb_cap"]


class TestPlaceholderProtectionAndInjuryPrecision:
    def test_4leg_compounder_caps_allow_58c_steps(self):
        cfg = {"legs_per_step": 4, "min_leg_floor": 0.83, "max_leg_ceiling": 0.92, "target_steps": 20, "guards": []}
        with patch("backend.sports_engine.ladder_picker.LadderPicker.get_rollover_90_custom_config", return_value=cfg):
            caps = get_dynamic_compounder_caps(user_id=7, leg_count=4)
            assert caps["comb_cap"] >= 0.58
            assert caps["min_roi"] <= 65.0

    def test_nhl_single_ir_forward_does_not_blanket_veto_team(self):
        from backend.sports_engine.compounder_step_researcher import check_teammate_usage_spike_veto
        fake_inj = {
            "NHL:st. louis blues": [{"name": "Dillon Dube", "pos": "C", "status": "Injured Reserve"}],
            "NFL:houston texans": [{"name": "David Montgomery", "pos": "RB", "status": "Injured Reserve"}],
        }
        nhl_leg = {"ticker": "KXNHLPTS-26DEC13TBSTL-STLPBUCHNEVICH89-2", "side": "NO", "line": "Pavel Buchnevich: 2+"}
        nfl_leg = {"ticker": "KXNFLRSHYDS-26DEC13HOUJAX-HOUWMARKS27-80", "side": "NO", "line": "Woody Marks: 80+"}
        assert check_teammate_usage_spike_veto(nhl_leg, team_pos_out=fake_inj) is None
        assert check_teammate_usage_spike_veto(nfl_leg, team_pos_out=fake_inj) is not None

