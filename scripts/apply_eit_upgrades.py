import sys

path = r"C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\btc\auto_executor\saas_broadcaster.py"
with open(path, "r", encoding="utf-8") as f:
    text = f.read()

# ----------------------------------------------------
# 1. UPGRADE 7-FACTOR CONFLUENCE WITH TIER 1 TREND IMMUNITY
# ----------------------------------------------------
target_1 = """                                    if not _council_unanimous_high:

                                        if is_gemini_every_interval or is_auto_force or is_one_shot:

                                            _old_side = side.upper()"""

replacement_1 = """                                    if not _council_unanimous_high:

                                        # EIT Upgrade 1: Tier 1 Trend Expansion Immunity
                                        # When Tier 1 conviction / Brownian survival >= 82% or Tier 1 lock, do NOT flip into contrarian chop
                                        _t1_surv = float((forecast.get("brownian") or {}).get("first_passage_survival_prob", 0.0) or 0.0)
                                        _has_trend_immunity = (_t1_surv >= 0.82) or (int(forecast.get("tier", 5) or 5) == 1)

                                        if _has_trend_immunity:
                                            logger.info(
                                                f"[SaaS Multitenant] 🛡️ EIT Trend Expansion Immunity: Suppressed 7-Factor contrarian flip on {side.upper()} "
                                                f"(Survival P: {_t1_surv*100:.1f}%, Tier={forecast.get('tier')}) for {user.get('username')} on {current_interval_id}"
                                            )
                                        elif is_gemini_every_interval or is_auto_force or is_one_shot:

                                            _old_side = side.upper()"""

if target_1 in text:
    text = text.replace(target_1, replacement_1, 1)
    print("Successfully patched 7-Factor Trend Expansion Immunity!")
else:
    print("Error: target_1 not found in saas_broadcaster.py")
    sys.exit(1)

# ----------------------------------------------------
# 2. UPGRADE SUB-45¢ ZERO-PASS FLIPPER WITH ASYMMETRIC CORRIDOR CLAMP
# ----------------------------------------------------
target_2 = """                            elif is_gemini_every_interval:

                                # Every-Interval Mandate: Zero skips. If candidate side is out-of-the-money (<45¢),

                                # the opposite side is in-the-money (>55¢). Flip to the winning side!

                                _old_side = side.upper()

                                side = "no" if _old_side == "YES" else "yes"

                                direction = side.upper()

                                raw_ask = active_m.get(f"{side}_ask")

                                market_price = float(raw_ask) if raw_ask is not None else (1.0 - market_price)

                                forecast = dict(forecast)

                                forecast["direction"] = direction

                                logger.info(

                                    f"[SaaS Multitenant] 🎯 Every-Interval Zero-Pass Flipper: {_old_side} ask was < $0.45. "

                                    f"Flipped to {direction} @ ${market_price:.2f} for {user.get('username')} on {current_interval_id}"

                                )"""

replacement_2 = """                            elif is_gemini_every_interval:

                                # Every-Interval Mandate: Zero skips.
                                # EIT Upgrade 2: Asymmetric Price Corridor Clamp
                                # Check opposite side ask before flipping: Never buy into premium > $0.58!
                                _old_side = side.upper()
                                _opp_side = "no" if _old_side == "YES" else "yes"
                                _raw_opp_ask = active_m.get(f"{_opp_side}_ask")
                                _opp_ask = float(_raw_opp_ask) if _raw_opp_ask is not None else (1.0 - market_price)

                                if _opp_ask <= 0.58:
                                    # Favorable asymmetry: opposite side is reasonably priced (45¢-58¢)
                                    side = _opp_side
                                    direction = side.upper()
                                    market_price = _opp_ask
                                    forecast = dict(forecast)
                                    forecast["direction"] = direction
                                    logger.info(
                                        f"[SaaS Multitenant] 🎯 Every-Interval Zero-Pass Flipper: {_old_side} ask was < $0.45 (${market_price:.2f}). "
                                        f"Flipped to {direction} @ ${_opp_ask:.2f} (<= 58¢ corridor) for {user.get('username')} on {current_interval_id}"
                                    )
                                else:
                                    # Opposite side is overpriced (> 58¢). Do NOT buy expensive contract.
                                    # Retain original side with resting limit order clamp at $0.45 floor.
                                    market_price = 0.45
                                    logger.info(
                                        f"[SaaS Multitenant] 🛡️ EIT Asymmetric Corridor Clamp: Opposite {_opp_side.upper()} ask (${_opp_ask:.2f}) > 58¢ ceiling! "
                                        f"Retaining original {direction} with resting limit clamp @ $0.45 for {user.get('username')} on {current_interval_id}"
                                    )"""

if target_2 in text:
    text = text.replace(target_2, replacement_2, 1)
    print("Successfully patched Asymmetric Price Corridor Clamp!")
else:
    print("Error: target_2 not found in saas_broadcaster.py")
    sys.exit(1)

with open(path, "w", encoding="utf-8") as f:
    f.write(text)

print("Patch applied and saved successfully.")
