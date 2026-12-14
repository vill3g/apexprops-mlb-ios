from backend.btc import gemini_quota


def test_quota_order_keys_demotes_transient_failures_and_clears_on_success(monkeypatch):
    st = {"day": gemini_quota._pt_day(), "keys": {}, "premium_intervals": {}, "disabled_keys": {}}
    monkeypatch.setattr(gemini_quota, "_state", lambda: st)
    monkeypatch.setattr(gemini_quota, "_save", lambda *a, **kw: None)
    monkeypatch.setattr(gemini_quota, "_TRANSIENT_PENALTIES", {})

    k_bad = "AIzaSy-bad-key-0001"
    k_good = "AIzaSy-good-key-0002"

    # Even if k_good has used=1 and k_bad has used=0, a transient timeout/503 demotes k_bad
    gemini_quota.record_success(k_good, "gemini-3.5-flash-lite")
    gemini_quota.record_transient_failure(k_bad, "gemini-3.5-flash-lite")

    ordered = gemini_quota.order_keys([k_bad, k_good], "gemini-3.5-flash-lite")
    assert ordered == [k_good, k_bad]

    # Succeeding on k_bad clears its transient penalty and moves k_bad back ahead (used=1 vs used=1/2)
    gemini_quota.record_success(k_bad, "gemini-3.5-flash-lite")
    assert (k_bad, "gemini-3.5-flash-lite") not in gemini_quota._TRANSIENT_PENALTIES
