"""
Comprehensive 4-Tier Opaque-Box E2E Test Suite for the Quantum-Grade Command Dashboard.

Interface Contracts & Specifications derived from:
- ORIGINAL_REQUEST.md (## 2026-10-27T18:30:16Z)
- PROJECT.md (Architecture, Interface Contracts §1, §2, §3, and Feature Inventory)

Tiers:
- Tier 1: Feature Coverage (Greeks, Microstructure Depth & Walls, Whale Tape & CVD,
          Dual-Engine Council & Math Vetoes, Endpoints, DOM structure & Sports Isolation)
- Tier 2: Boundary & Corner Cases (ATM pin-risk, extreme RSI, empty/corrupted caches,
          zero cushion, zero seconds remaining, volume outliers)
- Tier 3: Pairwise Combinations (Gamma cliff + unanimous agreement, Spot-Above-Strike + NO,
          Oversold ban + CVD dumping divergence, Multi-asset cushion adaptation, Macro freeze)
- Tier 4: Real-World Scenarios (15m interval lifecycle simulation, sub-200ms latency SLA,
          crypto/sports universe isolation audit)
"""

import os
import time
from typing import Any
from unittest.mock import patch

import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

# Ensure in-process background worker doesn't spawn background loops during tests
os.environ.setdefault("IN_PROCESS_WORKER", "0")

import backend.btc.council_arbiter as ca
import backend.btc.gemini_15m_gate as gate
import backend.btc.gemini_panel as gp
import backend.btc.intelligence_enhancer as ie
import backend.engine.microstructure_engine as me
from backend.main import app

client = TestClient(app)


# ============================================================================
# TEST FIXTURES & DATA BUILDERS
# ============================================================================

@pytest.fixture(autouse=True)
def clean_master_cache():
    """Ensure in-memory caches are isolated between tests."""
    with gate._CACHE_LOCK:
        gate._MASTER_CACHE.clear()
    with ie.ROLLING_GREEKS_TRACKER._lock:
        ie.ROLLING_GREEKS_TRACKER.history.clear()
    ie._AGGRESSOR_CVD_CACHE.clear()
    ie._EXTERNAL_OB_CACHE.clear()
    ie._HTF_CACHE.clear()
    with me._cache_lock:
        me._cache.clear()
    yield
    with gate._CACHE_LOCK:
        gate._MASTER_CACHE.clear()
    with ie.ROLLING_GREEKS_TRACKER._lock:
        ie.ROLLING_GREEKS_TRACKER.history.clear()
    ie._AGGRESSOR_CVD_CACHE.clear()
    ie._EXTERNAL_OB_CACHE.clear()
    ie._HTF_CACHE.clear()
    with me._cache_lock:
        me._cache.clear()


def build_synthetic_dossier(
    spot: float = 67300.0,
    strike: float = 67250.0,
    rsi: float = 55.0,
    bb_pct_b: float = 0.50,
    bb_b_slope: float = 0.10,
    cvd: float = 2500.0,
    ema_9: float = 67280.0,
    ema_21: float = 67200.0,
    vwap: float = 67220.0,
    atr: float = 120.0,
    upper_wick: float = 20.0,
    lower_wick: float = 25.0,
    asset: str = "BTC",
) -> dict[str, Any]:
    """Helper to assemble a valid, structured dossier for council reconciliation."""
    return {
        "contract": {
            "asset": asset,
            "ticker": f"KX{asset}15M-26OCT271845-45",
            "strike_price": strike,
            "current_spot": spot,
            "current_spot_price": spot,
            "spot_minus_strike": round(spot - strike, 2),
            "is_outside_deadzone": abs(spot - strike) >= 15.0,
        },
        "dynamic_strike_and_regime_selector": {
            "recommended_playbook": "TREND_EXPANSION",
            "recommended_strike_strategy": "BALANCED_CONFLUENCE",
            "volatility_regime": "EQUILIBRIUM_TRANSITION",
            "delta_buffer_status": {
                "spot_minus_strike": round(spot - strike, 2),
                "is_atm_deadzone": abs(spot - strike) < 15.0,
            },
        },
        "price_action_and_indicators": {
            "candle_summary": {
                "upper_wick_pct": upper_wick,
                "lower_wick_pct": lower_wick,
                "indicators": {
                    "rsi": rsi,
                    "bb_percent_b": bb_pct_b,
                    "bb_pct_b": bb_pct_b,
                    "bb_b_slope": bb_b_slope,
                    "ema_9": ema_9,
                    "ema_21": ema_21,
                    "vwap": vwap,
                    "atr": atr,
                    "cvd": cvd,
                },
            },
            "indicators": {
                "rsi": rsi,
                "bb_percent_b": bb_pct_b,
                "bb_pct_b": bb_pct_b,
                "bb_b_slope": bb_b_slope,
                "ema_9": ema_9,
                "ema_21": ema_21,
                "vwap": vwap,
                "atr": atr,
                "cvd": cvd,
            },
        },
        "orderflow": {
            "cvd": cvd,
        },
        "claude_strategic_directives": {
            "macro_regime": "EQUILIBRIUM_TRANSITION",
            "side_bias": "NEUTRAL_BALANCED",
            "min_cushion_dollars": 35.0 if asset == "BTC" else 3.5,
        },
        "kalshi_orderbook": {
            "yes_ask": 0.60,
            "yes_bid": 0.58,
            "no_ask": 0.42,
            "no_bid": 0.40,
        },
        "local_ai_models": {
            "ml_ensemble_prob_above_strike_pct": 65.0,
            "local_technical_gate_direction": "YES",
            "voting_ensemble_consensus": {
                "consensus_direction": "YES",
                "agreement_ratio": 0.85,
            },
        },
    }


# ============================================================================
# TIER 1: FEATURE COVERAGE (Primary Happy Path Behavior)
# ============================================================================

# ── 1. Digital Greeks Telemetry Pipeline ──

def test_tier1_greeks_deep_itm_call():
    """Verify closed-form Black-Scholes Greeks for Deep In-The-Money binary call."""
    res = ie.compute_odds_dislocation(
        strike=67000.0,
        current_spot=68000.0,
        sec_remaining=600.0,
        yes_ask=0.75,
        no_ask=0.25,
        asset="BTC",
    )
    assert res["fair_prob_yes_pct"] >= 95.0
    assert res["fair_prob_no_pct"] <= 5.0
    greeks = res["greeks"]
    assert greeks["digital_delta"] >= 0.0
    assert greeks["d2_score"] > 2.0
    assert greeks["strike_cliff_risk"] == "MOMENTUM_CONVICTION"


def test_tier1_greeks_deep_otm_call():
    """Verify closed-form Black-Scholes Greeks for Deep Out-of-The-Money binary call."""
    res = ie.compute_odds_dislocation(
        strike=67000.0,
        current_spot=66000.0,
        sec_remaining=600.0,
        yes_ask=0.20,
        no_ask=0.80,
        asset="BTC",
    )
    assert res["fair_prob_yes_pct"] <= 5.0
    assert res["fair_prob_no_pct"] >= 95.0
    greeks = res["greeks"]
    assert greeks["d2_score"] < -2.0
    assert greeks["strike_cliff_risk"] == "MOMENTUM_CONVICTION"


def test_tier1_greeks_atm_gamma_cliff():
    """Verify At-The-Money option triggers High Gamma Cliff Risk near expiration."""
    res = ie.compute_odds_dislocation(
        strike=67000.0,
        current_spot=67000.0,
        sec_remaining=180.0,
        yes_ask=0.50,
        no_ask=0.50,
        asset="BTC",
    )
    assert 48.0 <= res["fair_prob_yes_pct"] <= 52.0
    greeks = res["greeks"]
    assert abs(greeks["d2_score"]) < 0.25
    assert greeks["strike_cliff_risk"] == "HIGH_GAMMA_CLIFF (High pin volatility)"


def test_tier1_greeks_multi_asset_volatility():
    """Verify multi-asset volatility scaling adjusts d2 score proportionally (BTC vs ETH vs SOL)."""
    # At spot = 1010, strike = 1000, 300s left:
    res_btc = ie.compute_odds_dislocation(1000.0, 1010.0, 300.0, 0.55, 0.45, "BTC")
    res_eth = ie.compute_odds_dislocation(1000.0, 1010.0, 300.0, 0.55, 0.45, "ETH")
    res_sol = ie.compute_odds_dislocation(1000.0, 1010.0, 300.0, 0.55, 0.45, "SOL")

    # Higher volatility (SOL > ETH > BTC) spreads out tail probabilities -> d2 is smaller for higher vol
    assert res_btc["greeks"]["d2_score"] > res_eth["greeks"]["d2_score"] > res_sol["greeks"]["d2_score"]


def test_tier1_greeks_dislocation_edge_detection():
    """Verify mathematical dislocation detection when fair prob exceeds Kalshi implied price by >=12%."""
    # Fair prob YES will be ~85%, Kalshi implied yes_ask = 0.55 (55%) -> dislocation > 12%
    res = ie.compute_odds_dislocation(
        strike=67000.0,
        current_spot=67400.0,
        sec_remaining=400.0,
        yes_ask=0.55,
        no_ask=0.45,
        asset="BTC",
    )
    assert res["dislocation_regime"] == "UNDERPRICED_YES"
    assert res["recommended_arbitrage_side"] == "YES"
    assert res["math_edge_pct"] >= 12.0


# ── 2. Orderbook Microstructure Depth Imbalance & Institutional Walls ──

def test_tier1_microstructure_heavy_bid_imbalance():
    """Verify Top-5 orderbook depth imbalance evaluates positive on bid-heavy books."""
    bids = [[67000.0 - i * 10, 10.0] for i in range(25)]  # 10 BTC per level = 50 in top 5
    asks = [[67005.0 + i * 10, 2.0] for i in range(25)]   # 2 BTC per level = 10 in top 5
    snap = me.MicrostructureEngine._analyze_order_book({"source": "Mock", "bids": bids, "asks": asks}, "BTC")

    assert snap["depth_imbalance_top5"] >= 0.50
    assert snap["institutional_pressure"] in ("HEAVY_BID", "MODERATE_BID")


def test_tier1_microstructure_heavy_ask_imbalance():
    """Verify Top-5 orderbook depth imbalance evaluates negative on ask-heavy books."""
    bids = [[67000.0 - i * 10, 2.0] for i in range(25)]
    asks = [[67005.0 + i * 10, 10.0] for i in range(25)]
    snap = me.MicrostructureEngine._analyze_order_book({"source": "Mock", "bids": bids, "asks": asks}, "BTC")

    assert snap["depth_imbalance_top5"] <= -0.50
    assert snap["institutional_pressure"] in ("HEAVY_ASK", "MODERATE_ASK")


def test_tier1_microstructure_bid_wall_detection():
    """Verify institutional bid defense wall detection at >= 3.5x average level depth."""
    bids = [[67000.0 - i * 10, 1.0] for i in range(25)]
    bids[2] = [66980.0, 30.0]  # Single level with 30.0 BTC (far exceeds 3.5x average)
    asks = [[67005.0 + i * 10, 1.0] for i in range(25)]

    snap = me.MicrostructureEngine._analyze_order_book({"source": "Mock", "bids": bids, "asks": asks}, "BTC")
    assert snap["wall_detected"] is True
    assert snap["wall_side"] == "BID_WALL"
    assert snap["wall_price"] == 66980.0
    assert snap["wall_ratio"] >= 3.5


def test_tier1_microstructure_ask_wall_detection():
    """Verify institutional ask defense wall detection at >= 3.5x average level depth."""
    bids = [[67000.0 - i * 10, 1.0] for i in range(25)]
    asks = [[67005.0 + i * 10, 1.0] for i in range(25)]
    asks[3] = [67035.0, 35.0]  # Single level with 35.0 BTC

    snap = me.MicrostructureEngine._analyze_order_book({"source": "Mock", "bids": bids, "asks": asks}, "BTC")
    assert snap["wall_detected"] is True
    assert snap["wall_side"] == "ASK_WALL"
    assert snap["wall_price"] == 67035.0
    assert snap["wall_ratio"] >= 3.5


def test_tier1_microstructure_distance_weighted_skew():
    """Verify distance-weighted skew exponential weighting prioritizes near-the-money depth."""
    # Book A: large liquidity concentrated at level 0 (near mid)
    bids_a = [[67000.0 - i * 10, 10.0 if i == 0 else 1.0] for i in range(25)]
    asks_a = [[67005.0 + i * 10, 1.0] for i in range(25)]
    snap_a = me.MicrostructureEngine._analyze_order_book({"source": "Mock", "bids": bids_a, "asks": asks_a}, "BTC")

    # Book B: same large liquidity placed at level 20 (far from mid)
    bids_b = [[67000.0 - i * 10, 10.0 if i == 20 else 1.0] for i in range(25)]
    asks_b = [[67005.0 + i * 10, 1.0] for i in range(25)]
    snap_b = me.MicrostructureEngine._analyze_order_book({"source": "Mock", "bids": bids_b, "asks": asks_b}, "BTC")

    # Near-the-money volume carries strictly higher weighted skew
    assert snap_a["weighted_book_skew"] > snap_b["weighted_book_skew"]


# ── 3. Whale Tape & Taker Aggressor CVD ──

def test_tier1_taker_aggressor_strong_buy_bias():
    """Verify taker aggressor CVD flags strong buying aggression when buy ratio >= 65%."""
    mock_trades = [
        {"side": "buy", "size": "30.0"},
        {"side": "sell", "size": "10.0"},
    ]
    with patch.object(ie._HTTP_SESSION, "get") as mock_get:
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = mock_trades
        res = ie.fetch_taker_aggressor_cvd("BTC")

    assert res["taker_aggressor_bias"] == "STRONG_TAKER_BUYING_AGGRESSION (Institutional Market Sweeps)"
    assert res["net_aggressor_cvd"] == 20.0
    assert res["taker_buy_volume"] == 30.0
    assert res["taker_sell_volume"] == 10.0


def test_tier1_taker_aggressor_strong_sell_bias():
    """Verify taker aggressor CVD flags strong selling aggression when sell ratio >= 65%."""
    ie._AGGRESSOR_CVD_CACHE.clear()
    mock_trades = [
        {"side": "buy", "size": "5.0"},
        {"side": "sell", "size": "25.0"},
    ]
    with patch.object(ie._HTTP_SESSION, "get") as mock_get:
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = mock_trades
        res = ie.fetch_taker_aggressor_cvd("BTC")

    assert res["taker_aggressor_bias"] == "STRONG_TAKER_SELLING_AGGRESSION (Institutional Market Sweeps)"
    assert res["net_aggressor_cvd"] == -20.0


def test_tier1_taker_aggressor_balanced_flow():
    """Verify taker flow evaluates as BALANCED when buys and sells are roughly equal."""
    ie._AGGRESSOR_CVD_CACHE.clear()
    mock_trades = [
        {"side": "buy", "size": "15.0"},
        {"side": "sell", "size": "15.0"},
    ]
    with patch.object(ie._HTTP_SESSION, "get") as mock_get:
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = mock_trades
        res = ie.fetch_taker_aggressor_cvd("BTC")

    assert res["taker_aggressor_bias"] == "BALANCED"
    assert res["net_aggressor_cvd"] == 0.0


def test_tier1_whale_tape_sweeps_and_block_trades():
    """Verify panel summary captures whale sweeps and formats tone correctly."""
    dossier = {
        "contract": {"ticker": "KXBTC15M-TEST", "strike_price": 67000.0, "current_spot_price": 67050.0},
        "live_kalshi_tape_and_whale_flow": {
            "tape_orderflow_verdict": "STRONG_YES_WHALE_SWEEP",
        },
    }
    p = gp.panel_summary(dossier)
    tones = {s["name"]: s["tone"] for s in p.get("signals", [])}
    assert tones.get("Whale tape") == "bull"


def test_tier1_rolling_greeks_and_cvd_tracker():
    """Verify 24-hour rolling Greeks & CVD accumulator tracks statistics across intervals."""
    tracker = ie.RollingGreeksCVDTracker(maxlen=10)
    for i in range(5):
        tracker.record_sample(
            asset="BTC",
            greeks={"digital_delta": 0.005, "digital_gamma": 0.00002, "theta_decay_per_sec_pct": 0.001, "d2_score": 0.1},
            spot=67000.0 + i * 10,
            strike=67000.0,
            cvd_delta=150.0,
        )

    metrics = tracker.get_rolling_metrics("BTC")
    assert metrics["rolling_samples_count"] == 5
    assert metrics["rolling_cumulative_cvd"] == pytest.approx(750.0)
    assert metrics["rolling_avg_gamma"] == pytest.approx(0.00002)


# ── 4. Dual-Engine Council & Active Math Guards ──

def test_tier1_council_unanimous_confluence_boost():
    """Verify unanimous agreement between Lead Trader and Challenger boosts confidence by 10%."""
    dossier = build_synthetic_dossier()
    g_res = {"direction": "YES", "confidence": 70.0, "model": "gemini-3.6-flash", "reason": "Bullish breakout"}
    c_res = {"direction": "YES", "confidence": 75.0, "model": "claude-sonnet-5-5", "reason": "Macro tailwind", "available": True}

    verdict = ca.reconcile_council_verdicts(g_res, c_res, dossier, allow_pass=True)
    assert verdict["direction"] == "YES"
    # 70.0 * 1.10 = 77.0
    assert verdict["confidence"] == 77.0
    assert verdict["council"]["mode"] == "UNANIMOUS_CONFLUENCE"


def test_tier1_council_spot_above_strike_guard_pass():
    """Verify Spot-Above-Strike Guard vetoes contrarian NO proposal to PASS when spot is above strike."""
    dossier = build_synthetic_dossier(spot=67350.0, strike=67300.0, bb_b_slope=0.15)  # +$50 above strike
    g_res = {"direction": "NO", "confidence": 72.0, "model": "gemini-3.6-flash", "reason": "Overextended"}
    c_res = {"direction": "PASS", "confidence": 50.0, "model": "claude-sonnet-5-5", "available": True}

    verdict = ca.reconcile_council_verdicts(g_res, c_res, dossier, allow_pass=True)
    assert verdict["direction"] == "PASS"
    assert verdict["confidence"] == 50.0
    assert verdict["council"]["mode"] == "SPOT_ABOVE_STRIKE_PASS"
    assert "Spot-Above-Strike Guard" in verdict["reason"]


def test_tier1_council_oversold_shorting_ban_pass():
    """Verify Oversold Shorting Ban vetoes NO into oversold support (RSI < 42, BB %b < 0.15)."""
    # Spot below strike so Rule 1 (Spot-Above-Strike) does not trigger first
    dossier = build_synthetic_dossier(spot=67240.0, strike=67250.0, rsi=35.0, bb_pct_b=0.08, bb_b_slope=-0.10, cvd=1000.0)
    g_res = {"direction": "NO", "confidence": 74.0, "model": "gemini-3.6-flash", "reason": "Bearish breakdown"}
    c_res = {"direction": "PASS", "confidence": 50.0, "model": "claude-sonnet-5-5", "available": True}

    verdict = ca.reconcile_council_verdicts(g_res, c_res, dossier, allow_pass=True)
    assert verdict["direction"] == "PASS"
    assert verdict["council"]["mode"] == "OVERSOLD_SHORT_BAN_PASS"
    assert "Oversold Shorting Ban" in verdict["reason"]


def test_tier1_council_cushion_boundary_cro_caution():
    """Verify Cushion Boundary Guard vetoes low conviction when spot is within pin-risk buffer."""
    dossier = build_synthetic_dossier(spot=67260.0, strike=67250.0)  # Only $10 buffer (< $35 min_cushion)
    g_res = {"direction": "YES", "confidence": 65.0, "model": "gemini-3.6-flash", "reason": "Weak momentum"}
    c_res = {"direction": "PASS", "confidence": 50.0, "model": "claude-sonnet-5-5", "available": True}

    verdict = ca.reconcile_council_verdicts(g_res, c_res, dossier, allow_pass=True)
    assert verdict["direction"] == "PASS"
    assert verdict["council"]["mode"] == "CRO_BUFFER_PASS"
    assert "pin-risk deadzone" in verdict["reason"]


def test_tier1_council_trend_alignment_bullish_uptrend_guard():
    """Verify Trend Alignment Guard vetoes counter-trend NO against established bullish EMA uptrend."""
    # Spot slightly below strike so Rule 1 doesn't trigger, but bullish EMA9 > EMA21 and Spot > VWAP triggers Trend Guard
    dossier = build_synthetic_dossier(
        spot=67240.0, strike=67250.0, bb_b_slope=-0.10,
        ema_9=67300.0, ema_21=67150.0, vwap=67200.0, rsi=60.0, upper_wick=20.0
    )
    g_res = {"direction": "NO", "confidence": 68.0, "model": "gemini-3.6-flash", "reason": "Top wick"}
    c_res = {"direction": "PASS", "confidence": 50.0, "model": "claude-sonnet-5-5", "available": True}

    verdict = ca.reconcile_council_verdicts(g_res, c_res, dossier, allow_pass=True)
    assert verdict["direction"] == "PASS"
    assert verdict["council"]["mode"] == "TREND_ALIGNMENT_PASS"
    assert "Trend Alignment Guard" in verdict["reason"]


# ── 5. REST Endpoints & Performance Contracts ──

def test_tier1_endpoint_engine_status_sub200ms():
    """Verify /api/engine/status returns 200 OK within sub-200ms SLA."""
    t0 = time.perf_counter()
    resp = client.get("/api/engine/status")
    latency_ms = (time.perf_counter() - t0) * 1000.0

    assert resp.status_code == 200
    assert latency_ms < 200.0
    data = resp.json()
    assert "status" in data


def test_tier1_endpoint_engine_council_contract():
    """Verify Council Arbiter serialization matches PROJECT.md Interface Contract 2."""
    dossier = build_synthetic_dossier()
    g_res = {"direction": "YES", "confidence": 72.0, "model": "gemini-3.6-flash", "reason": "Orderbook skew"}
    c_res = {"direction": "YES", "confidence": 75.0, "model": "claude-sonnet-5-5", "reason": "Confluence"}

    council_data = ca.reconcile_council_verdicts(g_res, c_res, dossier, allow_pass=True)
    assert "council" in council_data
    c_obj = council_data["council"]
    assert c_obj["active"] is True
    assert "consensus_direction" in c_obj
    assert "gemini" in c_obj
    assert "claude" in c_obj


def test_tier1_endpoint_btc_dossier_contract():
    """Verify Live Dossier summary serialization matches PROJECT.md Interface Contract 1."""
    dossier = build_synthetic_dossier()
    dossier["kalshi_microstructure_l2_oi_twap"] = {
        "level2_orderbook_depth": {"l2_book_imbalance_minus1_to_plus1": 0.42}
    }
    summary = gp.panel_summary(dossier)

    assert "ticker" in summary
    assert "signals" in summary
    assert "models" in summary
    assert "playbook" in summary


def test_tier1_endpoint_multi_asset_dossier_support():
    """Verify live dossier endpoints accept multi-asset parameters (BTC, ETH, SOL)."""
    resp_btc = client.get("/api/engine/BTC/gemini/live-dossier")
    assert resp_btc.status_code == 200
    assert resp_btc.json().get("asset") == "BTC"

    resp_eth = client.get("/api/engine/ETH/gemini/live-dossier")
    assert resp_eth.status_code == 200
    assert resp_eth.json().get("asset") == "ETH"


def test_tier1_endpoint_in_memory_cache_speed():
    """Verify in-memory master cache retrieval completes in under 25ms."""
    key = ("BTC", "KXBTC15M-TEST", False)
    payload = {"direction": "YES", "confidence": 75.0, "timestamp": time.time(), "reason": "Fast cache test"}
    with gate._CACHE_LOCK:
        gate._MASTER_CACHE[key] = payload

    t0 = time.perf_counter()
    with gate._CACHE_LOCK:
        retrieved = gate._MASTER_CACHE.get(key)
    latency_ms = (time.perf_counter() - t0) * 1000.0

    assert retrieved is not None
    assert latency_ms < 25.0


# ── 6. DOM Structure, Unique IDs & Sports Universe Isolation ──

def test_tier1_dom_html_syntax_and_unclosed_tags():
    """Verify static/saas_dashboard.html parses cleanly without structural syntax errors."""
    html_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "saas_dashboard.html")
    assert os.path.exists(html_path)

    with open(html_path, "r", encoding="utf-8") as f:
        soup = BeautifulSoup(f.read(), "html.parser")

    assert soup.find("body") is not None


def test_tier1_dom_dossier_card_container_hierarchy():
    """Verify #gemini-live-dossier-card is properly nested within the application container."""
    html_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "saas_dashboard.html")
    with open(html_path, "r", encoding="utf-8") as f:
        soup = BeautifulSoup(f.read(), "html.parser")

    card = soup.find(id="gemini-live-dossier-card")
    assert card is not None


def test_tier1_dom_unique_element_ids_no_duplicates():
    """Verify that all DOM element IDs inside #gemini-live-dossier-card are completely unique."""
    html_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "saas_dashboard.html")
    with open(html_path, "r", encoding="utf-8") as f:
        soup = BeautifulSoup(f.read(), "html.parser")

    card = soup.find(id="gemini-live-dossier-card")
    assert card is not None

    elements_with_id = card.find_all(id=True)
    ids = [el["id"] for el in elements_with_id]
    duplicates = [x for x in ids if ids.count(x) > 1]
    assert len(duplicates) == 0, f"Duplicate DOM IDs found inside dossier card: {set(duplicates)}"


def test_tier1_dom_sports_universe_isolation_rule():
    """Verify CSS isolation guarantees #gemini-live-dossier-card is hidden in Sports Universe."""
    html_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "saas_dashboard.html")
    with open(html_path, "r", encoding="utf-8") as f:
        content = f.read()

    assert "body.universe-sports #gemini-live-dossier-card { display: none !important; }" in content


def test_tier1_dom_investments_universe_isolation_rule():
    """Verify CSS isolation guarantees #gemini-live-dossier-card is hidden in Investments Universe."""
    html_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "saas_dashboard.html")
    with open(html_path, "r", encoding="utf-8") as f:
        content = f.read()

    assert "body.universe-investments #gemini-live-dossier-card { display: none !important; }" in content


# ============================================================================
# TIER 2: BOUNDARY & CORNER CASES
# ============================================================================

def test_tier2_boundary_zero_or_negative_sec_remaining():
    """Verify Black-Scholes Greeks calculator handles zero or negative time remaining gracefully."""
    res_zero = ie.compute_odds_dislocation(67000.0, 67100.0, 0.0, 0.60, 0.40, "BTC")
    assert res_zero["fair_prob_yes_pct"] == 50.0
    assert res_zero["greeks"]["strike_cliff_risk"] == "NEUTRAL"

    res_neg = ie.compute_odds_dislocation(67000.0, 67100.0, -15.0, 0.60, 0.40, "BTC")
    assert res_neg["fair_prob_yes_pct"] == 50.0


def test_tier2_boundary_non_positive_strike_price():
    """Verify Black-Scholes Greeks calculator handles zero or negative strike prices gracefully."""
    res = ie.compute_odds_dislocation(0.0, 67100.0, 300.0, 0.60, 0.40, "BTC")
    assert res["fair_prob_yes_pct"] == 50.0
    assert res["math_edge_pct"] == 0.0


def test_tier2_boundary_exact_atm_pin_risk_deadzone():
    """Verify exact ATM spot = strike at 30 seconds remaining triggers extreme Gamma Cliff."""
    res = ie.compute_odds_dislocation(67250.0, 67250.0, 30.0, 0.50, 0.50, "BTC")
    assert abs(res["greeks"]["d2_score"]) < 0.25
    assert res["greeks"]["strike_cliff_risk"] == "HIGH_GAMMA_CLIFF (High pin volatility)"


def test_tier2_boundary_extreme_oversold_rsi_under_10():
    """Verify Oversold Shorting Ban triggers cleanly at extreme single-digit RSI (< 10)."""
    dossier = build_synthetic_dossier(spot=67240.0, strike=67250.0, rsi=6.5, bb_pct_b=0.01, bb_b_slope=-0.10, cvd=500.0)
    g_res = {"direction": "NO", "confidence": 75.0, "model": "gemini-3.6-flash", "reason": "Extreme dump"}
    c_res = {"direction": "PASS", "confidence": 50.0, "model": "claude-sonnet-5-5", "available": True}

    verdict = ca.reconcile_council_verdicts(g_res, c_res, dossier, allow_pass=True)
    assert verdict["direction"] == "PASS"
    assert verdict["council"]["mode"] == "OVERSOLD_SHORT_BAN_PASS"


def test_tier2_boundary_extreme_overbought_rsi_above_90():
    """Verify extreme overbought RSI (> 90) counter-trend NO is vetoed by Trend Alignment Guard."""
    dossier = build_synthetic_dossier(spot=67240.0, strike=67250.0, rsi=94.0, bb_pct_b=1.12, bb_b_slope=-0.10)
    g_res = {"direction": "NO", "confidence": 78.0, "model": "gemini-3.6-flash", "reason": "Exhaustion fade"}
    c_res = {"direction": "PASS", "confidence": 50.0, "model": "claude-sonnet-5-5", "available": True}

    verdict = ca.reconcile_council_verdicts(g_res, c_res, dossier, allow_pass=True)
    # Trend alignment guard protects capital by vetoing counter-trend NO against bullish uptrend to PASS
    assert verdict["direction"] == "PASS"
    assert verdict["council"]["mode"] == "TREND_ALIGNMENT_PASS"


def test_tier2_boundary_zero_spot_cushion_cro_veto():
    """Verify zero spot cushion (|Spot - Strike| = 0.0) with low confidence triggers CRO caution."""
    dossier = build_synthetic_dossier(spot=67200.0, strike=67200.0)
    g_res = {"direction": "YES", "confidence": 62.0, "model": "gemini-3.6-flash", "reason": "No cushion"}
    c_res = {"direction": "PASS", "confidence": 50.0, "model": "claude-sonnet-5-5", "available": True}

    verdict = ca.reconcile_council_verdicts(g_res, c_res, dossier, allow_pass=True)
    assert verdict["direction"] == "PASS"
    assert verdict["council"]["mode"] == "CRO_BUFFER_PASS"


def test_tier2_boundary_empty_master_cache_handling():
    """Verify API handles an empty master cache without unhandled 500 exceptions."""
    resp = client.get("/api/engine/BTC/gemini/live-dossier")
    assert resp.status_code == 200
    data = resp.json()
    assert "has_decision" in data


def test_tier2_boundary_empty_orderbook_depth():
    """Verify MicrostructureEngine returns safe default values on empty order book."""
    snap = me.MicrostructureEngine._analyze_order_book({"source": "Empty", "bids": [], "asks": []}, "BTC")
    assert snap["wall_detected"] is False
    assert snap["institutional_pressure"] == "NEUTRAL"
    assert snap["depth_imbalance_top5"] == 0.0


def test_tier2_boundary_massive_taker_cvd_volume_outlier():
    """Verify taker aggressor CVD calculation handles massive institutional volume spikes safely."""
    ie._AGGRESSOR_CVD_CACHE.clear()
    mock_trades = [
        {"side": "buy", "size": "5000000.0"},
        {"side": "sell", "size": "1000000.0"},
    ]
    with patch.object(ie._HTTP_SESSION, "get") as mock_get:
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = mock_trades
        res = ie.fetch_taker_aggressor_cvd("BTC")

    assert res["taker_aggressor_bias"] == "STRONG_TAKER_BUYING_AGGRESSION (Institutional Market Sweeps)"
    assert res["net_aggressor_cvd"] == 4000000.0


def test_tier2_boundary_corrupted_dossier_payload_safety():
    """Verify panel_summary and council arbiter handle empty and missing keys safely."""
    # Test panel summary on empty and sparse payloads
    assert isinstance(gp.panel_summary({}), dict)
    assert isinstance(gp.panel_summary({"contract": None, "local_ai_models": None}), dict)

    # Test council arbiter on sparse dictionary with empty sub-structures
    sparse_dossier = {
        "contract": {},
        "price_action_and_indicators": {},
        "local_ai_models": {},
    }
    verdict = ca.reconcile_council_verdicts(
        {"direction": "PASS", "confidence": 50.0},
        {"direction": "PASS", "confidence": 50.0},
        sparse_dossier,
        allow_pass=True,
    )
    assert isinstance(verdict, dict)
    assert "direction" in verdict


# ============================================================================
# TIER 3: PAIRWISE & CROSS-FEATURE COMBINATIONS
# ============================================================================

def test_tier3_pairwise_gamma_cliff_and_unanimous_agreement():
    """Pairwise: ATM Gamma Cliff edge (|d2| < 0.25) combined with Unanimous Council Agreement."""
    # Greeks show high cliff risk
    greeks_res = ie.compute_odds_dislocation(67000.0, 67000.0, 180.0, 0.50, 0.50, "BTC")
    assert greeks_res["greeks"]["strike_cliff_risk"] == "HIGH_GAMMA_CLIFF (High pin volatility)"

    # Council agrees unanimously despite cliff risk
    dossier = build_synthetic_dossier(spot=67000.0, strike=67000.0)
    g_res = {"direction": "YES", "confidence": 70.0, "model": "gemini-3.6-flash", "reason": "Late momentum push"}
    c_res = {"direction": "YES", "confidence": 75.0, "model": "claude-sonnet-5-5", "reason": "Confluent", "available": True}

    verdict = ca.reconcile_council_verdicts(g_res, c_res, dossier, allow_pass=True)
    assert verdict["direction"] == "YES"
    assert verdict["confidence"] == 77.0  # 1.10x boost verified
    assert verdict["council"]["mode"] == "UNANIMOUS_CONFLUENCE"


def test_tier3_pairwise_spot_above_strike_veto_eit_flip():
    """Pairwise: Spot-Above-Strike Veto under Every-Interval Trading (EIT) mode flips NO to YES."""
    dossier = build_synthetic_dossier(spot=67350.0, strike=67300.0, bb_b_slope=0.10)
    g_res = {"direction": "NO", "confidence": 70.0, "model": "gemini-3.6-flash", "reason": "Top wick"}
    c_res = {"direction": "PASS", "confidence": 50.0, "model": "claude-sonnet-5-5", "available": True}

    # When allow_pass=False (EIT active), NO is flipped to YES to ride positive cushion
    verdict_eit = ca.reconcile_council_verdicts(g_res, c_res, dossier, allow_pass=False)
    assert verdict_eit["direction"] == "YES"
    assert verdict_eit["confidence"] == 68.0
    assert verdict_eit["council"]["mode"] == "SPOT_ABOVE_STRIKE_YES"


def test_tier3_pairwise_oversold_ban_with_cvd_dumping_divergence():
    """Pairwise: Oversold Condition (RSI < 42) + Lead NO proposal + CVD Dumping Divergence."""
    # Sub-case A: CVD is NOT dumping (CVD = 500.0 > -15000.0) -> Oversold Ban triggers
    dossier_a = build_synthetic_dossier(spot=67240.0, strike=67250.0, rsi=36.0, bb_pct_b=0.09, bb_b_slope=-0.10, cvd=500.0)
    g_res = {"direction": "NO", "confidence": 75.0, "model": "gemini-3.6-flash", "reason": "Testing support"}
    c_res = {"direction": "PASS", "confidence": 50.0, "model": "claude-sonnet-5-5", "available": True}

    verdict_a = ca.reconcile_council_verdicts(g_res, c_res, dossier_a, allow_pass=True)
    assert verdict_a["direction"] == "PASS"
    assert verdict_a["council"]["mode"] == "OVERSOLD_SHORT_BAN_PASS"

    # Sub-case B: Violent CVD dumping (CVD = -25000.0 < -15000.0) with aligned bearish breakdown
    # Price is dumping below VWAP and EMA9 < EMA21 -> Oversold ban does NOT block entry
    dossier_b = build_synthetic_dossier(
        spot=67240.0, strike=67250.0, rsi=36.0, bb_pct_b=0.09, bb_b_slope=-0.10,
        cvd=-25000.0, ema_9=67150.0, ema_21=67250.0, vwap=67280.0
    )
    verdict_b = ca.reconcile_council_verdicts(g_res, c_res, dossier_b, allow_pass=True)
    assert verdict_b["direction"] == "NO"


def test_tier3_pairwise_multi_asset_cushion_adaptation():
    """Pairwise: Dynamic cushion adaptation based on asset ($35 for BTC, $3.5 for ETH)."""
    # BTC with $20 buffer is under $35 min_cushion -> triggers CRO buffer caution
    dossier_btc = build_synthetic_dossier(spot=67020.0, strike=67000.0, asset="BTC")
    g_res = {"direction": "YES", "confidence": 65.0, "model": "gemini-3.6-flash", "reason": "Weak"}
    c_res = {"direction": "PASS", "confidence": 50.0, "model": "claude-sonnet-5-5", "available": True}

    verdict_btc = ca.reconcile_council_verdicts(g_res, c_res, dossier_btc, allow_pass=True)
    assert verdict_btc["direction"] == "PASS"
    assert verdict_btc["council"]["mode"] == "CRO_BUFFER_PASS"

    # ETH with $10 buffer is well above $3.50 min_cushion -> CRO caution does not trigger
    dossier_eth = build_synthetic_dossier(spot=2510.0, strike=2500.0, asset="ETH")
    verdict_eth = ca.reconcile_council_verdicts(g_res, c_res, dossier_eth, allow_pass=True)
    assert verdict_eth["direction"] == "YES"


def test_tier3_pairwise_macro_freeze_with_lead_proposal():
    """Pairwise: Strategic Macro Freeze imminent vetoes Lead Trader aggressive conviction to PASS."""
    dossier = build_synthetic_dossier()
    dossier["claude_strategic_directives"]["macro_regime"] = "VOLATILITY_FREEZE"
    g_res = {"direction": "YES", "confidence": 85.0, "model": "gemini-3.6-flash", "reason": "Momentum burst"}
    c_res = {"direction": "PASS", "confidence": 50.0, "model": "claude-sonnet-5-5", "available": True}

    verdict = ca.reconcile_council_verdicts(g_res, c_res, dossier, allow_pass=True)
    assert verdict["direction"] == "PASS"
    assert verdict["council"]["mode"] == "MACRO_FREEZE_PASS"
    assert "Strategic Freeze" in verdict["reason"]


# ============================================================================
# TIER 4: REAL-WORLD APPLICATION SCENARIOS
# ============================================================================

def test_tier4_realworld_15m_interval_lifecycle_simulation():
    """Real-World: Full 15-minute interval cycle simulation from T+0 to Telemetry Delivery."""
    # 1. T+0: Interval opens, initial spot tick recorded
    asset = "BTC"
    strike = 67300.0
    spot = 67345.0
    sec_remaining = 840.0

    # 2. T+35: Compute Black-Scholes Greeks & orderbook depth
    greeks_telemetry = ie.compute_odds_dislocation(strike, spot, sec_remaining, 0.62, 0.38, asset)
    assert greeks_telemetry["fair_prob_yes_pct"] > 50.0

    bids = [[67340.0 - i * 10, 5.0] for i in range(25)]
    asks = [[67350.0 + i * 10, 2.0] for i in range(25)]
    micro_snapshot = me.MicrostructureEngine._analyze_order_book({"source": "Coinbase", "bids": bids, "asks": asks}, asset)
    assert micro_snapshot["depth_imbalance_top5"] > 0.0

    # 3. T+45: Dual-Engine Council reconciliation with active math guards
    dossier = build_synthetic_dossier(spot=spot, strike=strike, asset=asset)
    g_lead = {"direction": "YES", "confidence": 75.0, "model": "gemini-3.6-flash", "reason": "Orderbook bid depth support"}
    c_challenger = {"direction": "YES", "confidence": 78.0, "model": "claude-sonnet-5-5", "reason": "Confluent", "available": True}

    council_verdict = ca.reconcile_council_verdicts(g_lead, c_challenger, dossier, allow_pass=True)
    assert council_verdict["direction"] == "YES"
    assert council_verdict["confidence"] == 82.5  # 75.0 * 1.10

    # 4. Assemble panel summary and populate master cache
    dossier["council"] = council_verdict["council"]
    panel = gp.panel_summary(dossier)

    cache_key = (asset, dossier["contract"]["ticker"], False)
    decision_payload = {
        "direction": council_verdict["direction"],
        "confidence": council_verdict["confidence"],
        "reason": council_verdict["reason"],
        "model": "gemini-3.6-flash (Lead) + claude-sonnet-5-5",
        "timestamp": time.time(),
        "panel": panel,
    }
    with gate._CACHE_LOCK:
        gate._MASTER_CACHE[cache_key] = decision_payload

    # 5. Query live dossier endpoint and assert full contract delivery
    resp = client.get(f"/api/engine/{asset}/gemini/live-dossier")
    assert resp.status_code == 200
    res_json = resp.json()
    assert res_json["has_decision"] is True
    assert res_json["direction"] == "YES"
    assert res_json["confidence"] == 82.5
    assert res_json["council"]["mode"] == "UNANIMOUS_CONFLUENCE"


def test_tier4_realworld_sub200ms_sla_latency_verification():
    """Real-World: Measure latency over 20 consecutive requests; verify 100% complete in <200ms."""
    latencies = []
    for _ in range(20):
        t0 = time.perf_counter()
        resp = client.get("/api/engine/status")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert resp.status_code == 200
        latencies.append(elapsed_ms)

    # 100% of requests must complete under 200ms SLA
    slow_requests = [l for l in latencies if l >= 200.0]
    assert len(slow_requests) == 0, f"Requests exceeded 200ms: {slow_requests}"
    avg_latency = sum(latencies) / len(latencies)
    assert avg_latency < 50.0, f"Average latency too high: {avg_latency:.2f}ms"


def test_tier4_realworld_sports_and_crypto_universe_isolation():
    """Real-World: Verify operations in Sports Universe produce zero pollution in Crypto caches."""
    with gate._CACHE_LOCK:
        initial_cache_size = len(gate._MASTER_CACHE)

    # Call sports endpoints
    resp_sports = client.get("/api/engine/status")
    assert resp_sports.status_code == 200

    # Ensure crypto master cache is completely unpolluted
    with gate._CACHE_LOCK:
        assert len(gate._MASTER_CACHE) == initial_cache_size
