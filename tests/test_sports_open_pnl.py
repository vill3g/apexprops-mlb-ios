import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from backend.engine.kalshi_market_cache import KalshiMarketCache, get_market_cache_instance
from backend.engine.live_pnl import annotate_trade_live_pnl, _parlay_quote_cache


def test_parse_market_dict_preserves_mve_legs_and_result():
    parsed = KalshiMarketCache._parse_market_dict({
        "ticker": "KXMVECROSSCATEGORY-UNIT-1",
        "event_ticker": "KXMVECROSSCATEGORY-UNIT",
        "yes_bid_dollars": "0.0000",
        "yes_ask_dollars": "1.0000",
        "last_price_dollars": "0.5110",
        "status": "active",
        "result": "",
        "mve_selected_legs": [{"market_ticker": "UNIT-LEG-1", "side": "yes"}],
    })
    assert parsed["mve_selected_legs"] == [{"market_ticker": "UNIT-LEG-1", "side": "yes"}]
    assert parsed["result"] == ""
    assert parsed["yes_bid"] == 0.0
    assert parsed["yes_ask"] == 1.0
    assert parsed["last_price"] == 0.511


def test_pregame_mve_combo_matches_kalshi_zero_pnl():
    cache = get_market_cache_instance()
    _parlay_quote_cache.clear()
    cache._markets["KXMVECROSSCATEGORY-UNIT-1"] = KalshiMarketCache._parse_market_dict({
        "ticker": "KXMVECROSSCATEGORY-UNIT-1",
        "event_ticker": "KXMVECROSSCATEGORY-UNIT",
        "yes_bid_dollars": "0.0000",
        "yes_ask_dollars": "1.0000",
        "last_price_dollars": "0.5110",
        "status": "active",
        "result": "",
        "mve_selected_legs": [{"market_ticker": "UNIT-LEG-1", "side": "yes"}],
    })
    cache._markets["UNIT-LEG-1"] = {
        "ticker": "UNIT-LEG-1",
        "event_ticker": "EV-UNIT-1",
        "series_ticker": "KXNHLTOTAL",
        "yes_bid": 0.89,
        "yes_ask": 0.91,
        "no_bid": 0.09,
        "no_ask": 0.11,
        "last_price": 0.90,
        "status": "active",
        "result": "",
    }
    trade = {
        "id": "unit-combo-1",
        "ticker": "KXMVECROSSCATEGORY-UNIT-1",
        "side": "YES",
        "entry_price": 0.511,
        "count": 56.1,
        "status": "OPEN",
        "trading_style": "SPORTS_COMBO",
    }

    ann = annotate_trade_live_pnl(trade)
    assert ann["cur_price"] == 0.511
    assert ann["live_pnl"] == 0.0
    assert ann["mve_leg_stats"]["legs_total"] == 1
    assert ann["mve_leg_stats"]["legs_open"] == 1
    # Cache entry must still retain mve_selected_legs
    assert cache.get_market("KXMVECROSSCATEGORY-UNIT-1")["mve_selected_legs"]


def test_mve_combo_settled_leg_outcomes():
    cache = get_market_cache_instance()
    trade = {
        "id": "unit-combo-2",
        "ticker": "KXMVECROSSCATEGORY-UNIT-1",
        "side": "YES",
        "entry_price": 0.511,
        "count": 56.1,
        "status": "OPEN",
        "trading_style": "SPORTS_COMBO",
    }

    _parlay_quote_cache.clear()
    cache._markets["UNIT-LEG-1"]["status"] = "determined"
    cache._markets["UNIT-LEG-1"]["result"] = "no"
    lost = annotate_trade_live_pnl(trade)
    assert lost["cur_price"] == 0.0
    assert lost["live_pnl"] == round((0.0 - 0.511) * 56.1, 2)

    _parlay_quote_cache.clear()
    cache._markets["UNIT-LEG-1"]["result"] = "yes"
    won = annotate_trade_live_pnl(trade)
    assert won["cur_price"] == 1.0
    assert won["live_pnl"] == round((1.0 - 0.511) * 56.1, 2)


def test_single_leg_sports_bid_and_degenerate_spread():
    cache = get_market_cache_instance()
    cache._markets["KXNHLGAME-UNIT-LIQ"] = {
        "ticker": "KXNHLGAME-UNIT-LIQ",
        "event_ticker": "KXNHLGAME-UNIT",
        "series_ticker": "KXNHLGAME",
        "yes_bid": 0.78,
        "yes_ask": 0.80,
        "no_bid": 0.20,
        "no_ask": 0.22,
        "last_price": 0.79,
        "status": "active",
        "result": "",
    }
    t_liq = {
        "id": "unit-single-1",
        "ticker": "KXNHLGAME-UNIT-LIQ",
        "side": "YES",
        "entry_price": 0.70,
        "count": 10,
        "status": "OPEN",
        "trading_style": "SPORTS_SINGLE",
    }
    ann_liq = annotate_trade_live_pnl(t_liq)
    assert ann_liq["cur_price"] == 0.78
    assert ann_liq["live_pnl"] == 0.80

    cache._markets["KXNHLGAME-UNIT-WIDE"] = {
        "ticker": "KXNHLGAME-UNIT-WIDE",
        "event_ticker": "KXNHLGAME-UNITW",
        "series_ticker": "KXNHLGAME",
        "yes_bid": 0.01,
        "yes_ask": 0.99,
        "no_bid": 0.01,
        "no_ask": 0.99,
        "last_price": 0.55,
        "status": "active",
        "result": "",
    }
    t_wide = {
        "id": "unit-single-2",
        "ticker": "KXNHLGAME-UNIT-WIDE",
        "side": "YES",
        "entry_price": 0.55,
        "count": 10,
        "status": "OPEN",
        "trading_style": "SPORTS_SINGLE",
    }
    ann_wide = annotate_trade_live_pnl(t_wide)
    assert ann_wide["cur_price"] == 0.55
    assert ann_wide["live_pnl"] == 0.0


def test_unprefetched_combo_with_ml_reasoning_legs_does_not_drop_to_zero():
    cache = get_market_cache_instance()
    _parlay_quote_cache.clear()
    cache._markets.pop("KXMVECROSSCATEGORY-COLD-1", None)
    cache._markets["UNIT-LEG-1"] = {
        "ticker": "UNIT-LEG-1",
        "event_ticker": "EV-UNIT-1",
        "series_ticker": "KXNHLTOTAL",
        "yes_bid": 0.89,
        "yes_ask": 0.91,
        "no_bid": 0.09,
        "no_ask": 0.11,
        "last_price": 0.90,
        "status": "active",
        "result": "",
    }
    trade = {
        "id": "unit-cold-combo",
        "ticker": "KXMVECROSSCATEGORY-COLD-1",
        "side": "YES",
        "entry_price": 0.511,
        "count": 56.1,
        "status": "OPEN",
        "trading_style": "SPORTS_COMBO",
        "ml_reasoning": '{"legs": [{"market_ticker": "UNIT-LEG-1", "side": "yes"}]}',
    }
    ann = annotate_trade_live_pnl(trade)
    assert ann["cur_price"] == 0.511
    assert ann["live_pnl"] == 0.0
    assert ann["mve_leg_stats"]["legs_total"] == 1

