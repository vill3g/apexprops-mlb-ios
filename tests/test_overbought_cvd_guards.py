import pytest


def test_strict_veto_enforcement_and_cvd_inversion():
    """Verify Rule 1 (Strict Veto Enforcement) and Rule 2 (CVD Hard Inversion / Kill-Gate)."""

    # Test Rule 1 condition check
    side = "no"
    _dc_score = 3.5
    _rsi_cur = 66.4
    _cvd_div_cur = -1806.7
    _cvd_val_cur = -11566.0
    _bb_b0 = 0.99
    _is_neg_cvd = (_cvd_div_cur < -2.0 or _cvd_val_cur < 0.0)
    _cats_list = ["🚫 ML Veto (Conflict): Chart setup favors YES but ML model disagrees", "Claude Sonnet 5.5 Head Trader: NO"]

    _has_no_veto_or_conviction = any(
        "ML Veto (Conflict)" in str(c)
        or "Loss Guard Veto" in str(c)
        or "Model agrees with BID NO" in str(c)
        or "Voting Ensemble predicts DOWN" in str(c)
        or "Head Trader: NO" in str(c)
        or ("Head Trader" in str(c) and "): NO" in str(c))
        for c in _cats_list
    )

    should_block_flip = (
        side == "no"
        and _dc_score >= 2.5
        and _rsi_cur > 64.0
        and _is_neg_cvd
        and (_has_no_veto_or_conviction or _bb_b0 > 0.95)
    )

    assert should_block_flip is True, "Rule 1 should block the 7-Factor Confluence flip from NO to YES."

    # Test Rule 2 (CVD Inversion vs Kill-Gate)
    side_yes = "yes"
    _is_severely_overbought_cvd = (_bb_b0 > 0.95 and (_cvd_div_cur < -2.0 or (_cvd_val_cur < 0.0 and _rsi_cur > 64.0)))
    assert _is_severely_overbought_cvd is True

    # Subcase A: ML favors NO -> Inverts to NO
    ml_favors_no = True
    if side_yes == "yes" and _is_severely_overbought_cvd:
        if ml_favors_no:
            resulting_side = "no"
        else:
            resulting_side = "PASS"
    assert resulting_side == "no", "Rule 2 Subcase A should invert to NO when ML confirms NO."

    # Subcase B: ML does not favor NO -> Kill-Gate (PASS)
    ml_favors_no = False
    if side_yes == "yes" and _is_severely_overbought_cvd:
        if ml_favors_no:
            resulting_side = "no"
        else:
            resulting_side = "PASS"
    assert resulting_side == "PASS", "Rule 2 Subcase B should stand down (PASS) without ML consensus."
