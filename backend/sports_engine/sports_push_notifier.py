"""
Actionable Sports Universe Web Push Notifier (#6).
Sends deduplicated, concise Web Push alerts via backend.push_service.send_push_to_user for:
  - T-15m pre-kickoff re-vet swaps / confirmations
  - Autonomous step deployments (including Maker savings)
  - Step settlements (wins with Profit Vault skim, early cash-outs, losses)
  - Live leg-hit milestones (e.g. 3/5 and 4/5 legs hit!)
"""

import logging
import threading
import time
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

_DEDUP_LOCK = threading.Lock()
_SENT_DEDUP: Dict[str, float] = {}


def _should_send(dedup_key: str, ttl_sec: float = 1800.0) -> bool:
    now = time.time()
    with _DEDUP_LOCK:
        prev = _SENT_DEDUP.get(dedup_key, 0.0)
        if prev > 0.0 and (now - prev) < ttl_sec:
            return False
        _SENT_DEDUP[dedup_key] = now
        if len(_SENT_DEDUP) > 500:
            cutoff = now - 7200.0
            for k in [kk for kk, v in _SENT_DEDUP.items() if v < cutoff]:
                _SENT_DEDUP.pop(k, None)
        return True


def _dispatch(user_id: int, title: str, body: str, url: str = "/#sports") -> bool:
    try:
        from backend.push_service import send_push_to_user
        send_push_to_user(int(user_id), title, body, url=url)
        return True
    except Exception as e:
        logger.debug(f"[SportsPush] Dispatch skipped for user {user_id}: {e}")
        return False


def notify_t15_revet(
    user_id: int,
    ladder_type: str,
    step_num: int,
    swaps: List[str],
    combined_price: float,
    verdict: str = "APPROVE",
) -> bool:
    key = f"t15:{user_id}:{ladder_type}:{step_num}:{len(swaps)}"
    if not _should_send(key, ttl_sec=1200.0):
        return False
    lt_lbl = "90% Rollover" if str(ladder_type).upper() == "COMPOUNDER_100" else str(ladder_type)
    if swaps:
        title = f"🔄 {lt_lbl} Step {step_num} Updated (T-15m)"
        body = f"Swapped {len(swaps)} leg(s) before kickoff. Locked at {combined_price*100:.1f}¢ ({verdict})."
    else:
        title = f"✅ {lt_lbl} Step {step_num} Verified (T-15m)"
        body = f"All legs passed live quote, injury & Gemini checks at {combined_price*100:.1f}¢."
    return _dispatch(user_id, title, body)


def notify_step_deployed(
    user_id: int,
    ladder_type: str,
    step_num: int,
    wager: float,
    projected_payout: float,
    combined_price: float,
    exec_style: str = "TAKER_FALLBACK",
    saved_cents: float = 0.0,
) -> bool:
    key = f"deploy:{user_id}:{ladder_type}:{step_num}"
    if not _should_send(key, ttl_sec=600.0):
        return False
    lt_lbl = "90% Rollover" if str(ladder_type).upper() == "COMPOUNDER_100" else str(ladder_type)
    maker_note = f" (Maker saved {saved_cents:.1f}¢!)" if exec_style == "MAKER_SAVED" and saved_cents > 0 else ""
    title = f"🚀 {lt_lbl} Step {step_num} Deployed"
    body = f"${wager:.2f} → ${projected_payout:.2f} @ {combined_price*100:.1f}¢{maker_note}"
    return _dispatch(user_id, title, body)


def notify_step_settled(
    user_id: int,
    ladder_type: str,
    step_num: int,
    is_win: bool,
    payout: float,
    vault_skim: float = 0.0,
    vault_balance: float = 0.0,
) -> bool:
    key = f"settle:{user_id}:{ladder_type}:{step_num}:{is_win}"
    if not _should_send(key, ttl_sec=600.0):
        return False
    lt_lbl = "90% Rollover" if str(ladder_type).upper() == "COMPOUNDER_100" else str(ladder_type)
    if is_win:
        v_note = f" | 🔒 +${vault_skim:.2f} vaulted (${vault_balance:.2f} total)" if vault_skim > 0 else ""
        title = f"🏆 {lt_lbl} Step {step_num} WON!"
        body = f"Rolling ${payout:.2f} into Step {step_num + 1}{v_note}"
    else:
        v_note = f" | 🔒 Vault protected: ${vault_balance:.2f}" if vault_balance > 0 else ""
        title = f"⚠️ {lt_lbl} Step {step_num} Settled Loss"
        body = f"Reset to Step 1 automatically{v_note}"
    return _dispatch(user_id, title, body)


def notify_live_leg_milestone(
    user_id: int,
    challenge_id: str,
    step_num: int,
    hit_count: int,
    total_legs: int,
    live_chance_pct: Optional[int] = None,
) -> bool:
    if total_legs < 3 or hit_count < max(2, total_legs - 2) or hit_count >= total_legs:
        return False
    key = f"milestone:{challenge_id}:{step_num}:{hit_count}/{total_legs}"
    if not _should_send(key, ttl_sec=3600.0):
        return False
    pct_s = f" · Live win prob {live_chance_pct}%" if live_chance_pct else ""
    title = f"🔥 Step {step_num}: {hit_count}/{total_legs} Legs Hit!"
    body = f"{total_legs - hit_count} leg(s) left to clear Step {step_num}{pct_s}"
    return _dispatch(user_id, title, body)
