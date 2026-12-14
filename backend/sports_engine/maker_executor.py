"""
Maker-First Smart Limit Execution for Kalshi MVE Sports Combos (#4).
When safely before kickoff (>= 6 min) and the MVE spread is >= 2c, posts a passive
limit order 1c inside the ask for a short window to capture maker/spread savings.
If unfilled within the window, cancels the resting order and immediately falls back
to taker/RFQ execution so kickoff is never missed.
"""

import logging
import math
import time
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


def compute_passive_limit_price(bid: float, ask: float) -> Optional[float]:
    """
    Returns an improved passive limit price (strictly below ask, above or equal to bid + 1c)
    whenever ask - bid >= 0.02. Returns None if book is already 1c tight or invalid.
    """
    b = round(float(bid or 0.0), 4)
    a = round(float(ask or 0.0), 4)
    if b <= 0.0 or a <= 0.0 or a >= 0.99 or (a - b) < 0.0199:
        return None
    passive = round(max(b + 0.01, a - 0.01), 2)
    if passive >= round(a, 2) or passive < 0.05:
        return None
    return passive


def execute_maker_first_combo(
    kt: Any,
    combo_mkt_ticker: str,
    wager: float,
    combo_limit_price: float,
    mins_to_kickoff: Optional[float] = None,
    maker_wait_sec: float = 12.0,
) -> Dict[str, Any]:
    """
    Attempts passive limit placement on Kalshi MVE combo when >= 6m before kickoff and
    spread >= 2c. Falls back cleanly to RFQ / taker execution if unfilled.
    """
    w = float(wager or 0.0)
    ask_px = round(float(combo_limit_price or 0.50), 2)
    combo_count = max(1, int(math.floor(w / max(0.01, ask_px))))

    # Attempt passive maker fill only when we have comfortable pre-kickoff cushion
    if mins_to_kickoff is None or float(mins_to_kickoff) >= 6.0:
        try:
            mkt = kt.get_market(combo_mkt_ticker) if hasattr(kt, "get_market") else None
            if isinstance(mkt, dict):
                m_obj = mkt.get("market", mkt)
                live_bid = float(m_obj.get("yes_bid_dollars") or ((m_obj.get("yes_bid") or 0) / 100.0))
                live_ask = float(m_obj.get("yes_ask_dollars") or ((m_obj.get("yes_ask") or 0) / 100.0)) or ask_px
                passive_px = compute_passive_limit_price(live_bid, live_ask)
                if passive_px is not None and w >= passive_px and hasattr(kt, "place_sports_order"):
                    passive_cnt = int(math.floor(w / passive_px))
                    logger.info(
                        f"[MakerFirst] Posting passive limit on {combo_mkt_ticker}: "
                        f"{passive_cnt}x @ {passive_px*100:.0f}c (book {live_bid*100:.0f}c/{live_ask*100:.0f}c, "
                        f"wait {maker_wait_sec:.0f}s)"
                    )
                    p_res = kt.place_sports_order(
                        ticker=combo_mkt_ticker,
                        side="yes",
                        count=passive_cnt,
                        limit_price_dollars=passive_px,
                        dry_run=False,
                        slippage_buffer_dollars=0.0,
                        time_in_force="good_till_canceled",
                    )
                    oid = p_res.get("order_id") if isinstance(p_res, dict) else None
                    if p_res and p_res.get("success") and oid:
                        # Poll briefly for passive fill
                        deadline = time.time() + max(2.0, float(maker_wait_sec))
                        filled_ok = False
                        while time.time() < deadline:
                            time.sleep(2.0)
                            if hasattr(kt, "get_order"):
                                o_st = kt.get_order(oid) or {}
                                o_obj = o_st.get("order", o_st) if isinstance(o_st, dict) else {}
                                st_s = str(o_obj.get("status") or "").lower()
                                rem = int(o_obj.get("remaining_count") or 0)
                                if st_s in ("executed", "filled") or (st_s == "closed" and rem == 0):
                                    filled_ok = True
                                    break
                        if filled_ok:
                            saved_c = round((live_ask - passive_px) * 100.0, 1)
                            p_res["filled_price"] = passive_px
                            p_res["count"] = passive_cnt
                            p_res["execution_style"] = "MAKER_SAVED"
                            p_res["price_improvement_cents"] = saved_c
                            logger.info(
                                f"[MakerFirst] FILLED passive limit on {combo_mkt_ticker} @ {passive_px*100:.0f}c "
                                f"(saved {saved_c:.1f}c/contract vs {live_ask*100:.0f}c ask)!"
                            )
                            return p_res
                        # Unfilled -> cancel resting limit cleanly before taker fallback
                        if hasattr(kt, "cancel_order"):
                            try:
                                kt.cancel_order(oid)
                                logger.info(f"[MakerFirst] Unfilled after {maker_wait_sec:.0f}s; canceled {oid} and falling back to RFQ/taker.")
                            except Exception as ce:
                                logger.warning(f"[MakerFirst] Cancel warning for {oid}: {ce}")
        except Exception as me:
            logger.debug(f"[MakerFirst] Passive attempt skipped for {combo_mkt_ticker}: {me}")

    # Taker / RFQ Fallback (guaranteed kickoff fill)
    try:
        order_res = kt.execute_mve_combo_rfq(
            combo_market_ticker=combo_mkt_ticker,
            target_cost_dollars=w,
            target_ex=1,
            max_yes_price=round(min(0.95, ask_px + 0.01), 2),
        )
    except Exception as exc:
        order_res = {"success": False, "ambiguous": True, "error": str(exc)}

    whole_combo_count = int(math.floor(w / max(0.01, ask_px)))
    if not order_res.get("success") and not order_res.get("ambiguous") and whole_combo_count >= 1:
        try:
            # Must be immediate_or_cancel so an empty MVE book never returns RESTING (0 fills) as ACTIVE
            order_res = kt.place_sports_order(
                ticker=combo_mkt_ticker,
                side="yes",
                count=whole_combo_count,
                limit_price_dollars=ask_px,
                dry_run=False,
                slippage_buffer_dollars=0.0,
                time_in_force="immediate_or_cancel",
            )
        except Exception as exc:
            order_res = {"success": False, "ambiguous": True, "error": str(exc)}

    if isinstance(order_res, dict):
        order_res.setdefault("execution_style", "TAKER_FALLBACK")
        order_res.setdefault("price_improvement_cents", 0.0)
    return order_res
