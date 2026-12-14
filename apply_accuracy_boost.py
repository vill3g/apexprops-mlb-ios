import os

path = "backend/btc/auto_executor/saas_broadcaster.py"
with open(path, "r", encoding="utf-8") as f:
    content = f.read()

# 1. Update Conviction Floor: block < 65% unless conf >= 65%
target1 = """                                    logger.info(

                                        f"[SaaS Multitenant] 🧠 Gemini Master Decision for {user.get('username')} "

                                        f"on {current_interval_id}: {g_dir} @ {g_conf:.1f}% — {g_reason} [model={g_model}]"

                                    )"""

replacement1 = """                                    logger.info(

                                        f"[SaaS Multitenant] 🧠 Gemini Master Decision for {user.get('username')} "

                                        f"on {current_interval_id}: {g_dir} @ {g_conf:.1f}% — {g_reason} [model={g_model}]"

                                    )

                                    # ── STRICT CONVICTION FLOOR GATE (>= 65%) ──
                                    # Fading 50-59% coin-flips dramatically improves true settlement accuracy.
                                    if g_conf < 65.0 and not is_one_shot:
                                        logger.warning(
                                            f"[SaaS Multitenant] 🛑 CONVICTION FLOOR VETO: User {user.get('username')} "
                                            f"on {current_interval_id}: {g_dir} conviction {g_conf:.1f}% < 65.0% threshold. "
                                            f"Skipping coin-flip entry to protect settlement win rate."
                                        )
                                        return"""

if target1 in content:
    content = content.replace(target1, replacement1, 1)
    print("Successfully patched Conviction Floor Gate!")
else:
    print("FAILED to find target1 for Conviction Floor Gate")

# 2. Update Pin-Risk Cushion Gate:
target2 = """                        # Deterministic Programmatic Guard: Contested Brownian Pin Zone (Asset-Scaled!)
                        if ENABLE_BROWNIAN_PIN_VETO and not is_pure_ai:
                            _cur_spot_dist = abs(float(c_close_top) - float(strike))
                            _asset_pin = str(self.asset).upper()
                            _pin_thresh = 35.0 if _asset_pin == "BTC" else (2.50 if _asset_pin == "ETH" else 0.25)
                            if _cur_spot_dist < _pin_thresh and sec_left < 300:
                                logger.warning(
                                    f"[SaaS Multitenant] 🛡️ BROWNIAN PIN VETO on {current_interval_id} for user {user.get('username')}: "
                                    f"Contested {_asset_pin} cushion ${_cur_spot_dist:.2f} < ${_pin_thresh:.2f} within {sec_left}s (< 300s). Trade aborted."
                                )
                                return"""

replacement2 = """                        # Deterministic Programmatic Guard: Contested Brownian Pin Zone (Asset-Scaled!)
                        if ENABLE_BROWNIAN_PIN_VETO and not is_one_shot:
                            _cur_spot_dist = abs(float(c_close_top) - float(strike))
                            _asset_pin = str(self.asset).upper()
                            # 0.15 ATR or standard minimum asset cushion
                            _pin_atr = float(c_atr or 0.0)
                            _pin_thresh = max(40.0 if _asset_pin == "BTC" else (3.0 if _asset_pin == "ETH" else 0.30), 0.15 * _pin_atr)
                            # When under 600s (10m left) and spot is within pin zone, forbid unless conviction >= 80%
                            if _cur_spot_dist < _pin_thresh and sec_left < 600 and float(conf or 0.0) < 80.0:
                                logger.warning(
                                    f"[SaaS Multitenant] 🛡️ PIN-RISK CUSHION VETO on {current_interval_id} for user {user.get('username')}: "
                                    f"Contested {_asset_pin} cushion ${_cur_spot_dist:.2f} < ${_pin_thresh:.2f} with {sec_left}s remaining and sub-80% conviction ({conf:.1f}%). Trade aborted."
                                )
                                return"""

if target2 in content:
    content = content.replace(target2, replacement2, 1)
    print("Successfully patched Pin-Risk Cushion Gate!")
else:
    print("FAILED to find target2 for Pin-Risk Cushion Gate")

with open(path, "w", encoding="utf-8") as f:
    f.write(content)
print("File updated successfully.")
