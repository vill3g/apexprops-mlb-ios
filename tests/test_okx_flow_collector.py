"""The OKX flow logger must only record a 5-minute bar when all three OKX endpoints have it."""
from unittest.mock import MagicMock, patch

import backend.btc.okx_flow_collector as col


def _resp(rows):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = {"data": rows}
    return r


def test_uses_newest_bar_present_in_all_three_endpoints():
    ls = _resp([["1000", "2.0"], ["700", "1.9"]])
    taker = _resp([["700", "5", "6"]])          # lags one bar behind
    oi = _resp([["1000", "100", "7"], ["700", "99", "6"]])
    with patch.object(col.requests, "get", side_effect=[ls, taker, oi]):
        row = col._fetch_asset("BTC")
    assert row["ts_ms"] == 700                  # the newest bar all three share
    assert row["taker_sell"] == 5.0 and row["taker_buy"] == 6.0


def test_returns_none_when_no_bar_is_shared():
    with patch.object(col.requests, "get", side_effect=[_resp([["1000", "2"]]), _resp([["900", "1", "1"]]), _resp([["1000", "1", "1"]])]):
        assert col._fetch_asset("ETH") is None


def test_collect_once_does_not_write_duplicates(tmp_path, monkeypatch):
    monkeypatch.setattr(col, "LOG_PATH", str(tmp_path / "okx.csv"))
    monkeypatch.setattr(col, "DATA_DIR", str(tmp_path))
    row = {"ts_ms": 42, "asset": "BTC", "long_short_ratio": 2.0, "taker_sell": 1.0, "taker_buy": 1.0,
           "open_interest": 3.0, "open_interest_volume": 4.0}
    with patch.object(col, "_fetch_asset", return_value=row):
        assert col.collect_once() == 1
        assert col.collect_once() == 0
    assert sum(1 for _ in open(tmp_path / "okx.csv")) == 2   # header + one row
