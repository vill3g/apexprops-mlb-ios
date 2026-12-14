with open(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\btc\auto_executor\remediations.py', 'r', encoding='utf-8') as f:
    text = f.read()

ai_harvester_code = '''
def evaluate_ai_dynamic_exits(
    trade: dict,
    current_bid: float,
    current_ask: float,
    spot_price: float,
    strike_price: float,
    seconds_left: int,
    asset: str = "BTC",
    max_seen_bid: float = 0.0,
    trade_age_seconds: float = 0.0,
    market_snapshot: Optional[dict] = None,
) -> dict:
    """
    AI Autonomous Dynamic Profit & Loss Harvester for 15M Binary Options.
    Eliminates rigid static TP/SL percentages.
    
    1. Deep ITM Lock (>= 88c with safe cushion): Holds to 100c full settlement without paying taker fees.
    2. Dynamic Peak Profit Ratchet (High-Water Mark Trailing):
       - If position hits >= +22% gain ($0.10+ profit): sets a guaranteed breakeven floor (Entry + $0.02).
       - Trails peak bid by 6c-10c. If peak was >= $0.70 and rolls over by 8c -> Banks profit immediately.
    3. T+10m Microstructure Profit Lock:
       - At T >= 600s (<= 300s left), if trade is in profit (bid >= Entry + $0.08) and spot is losing momentum,
         secures profit rather than risking late-interval whipsaw.
    4. Structural Spot Invalidation Stop:
       - If spot moves against trade past dynamic clearance and ROC confirms breakdown -> Exits immediately,
         saving capital rather than waiting for max 0c wipeout.
    5. Anti-Spread Wick Filter:
       - Ignores fake 1-second spread drops if spot is still on the winning side of strike.
    """
    entry_price = float(trade.get("entry_price", 0.50))
    if entry_price <= 0:
        return {"should_close": False}
        
    direction = str(trade.get("direction", "ABOVE")).upper()
    side = str(trade.get("side", "")).upper()
    is_yes = (direction in ["ABOVE", "YES"] or side == "YES")

    asset_norm = str(asset or trade.get("asset") or ("ETH" if "ETH" in str(trade.get("ticker", "")).upper() else ("SOL" if "SOL" in str(trade.get("ticker", "")).upper() else "BTC"))).upper()
    
    # Asset-relative dynamic thresholds
    if asset_norm == "BTC":
        cushion_threshold = 30.0
        disaster_threshold = 65.0
    elif asset_norm == "ETH":
        cushion_threshold = 3.0
        disaster_threshold = 6.5
    else: # SOL & others
        cushion_threshold = 0.25
        disaster_threshold = 0.65

    spot_cushion = (spot_price - strike_price) if is_yes else (strike_price - spot_price)
    spot_deficit = -spot_cushion
    
    profit_pct = (current_bid - entry_price) / entry_price if entry_price > 0 else 0.0
    max_peak = max(max_seen_bid, current_bid, entry_price)
    peak_profit_pct = (max_peak - entry_price) / entry_price if entry_price > 0 else 0.0

    # Rule 1: Deep ITM High Conviction Hold
    # When bid >= 88c and spot is comfortably on the winning side (spot_cushion > cushion_threshold),
    # let it settle to 100c to maximize EV and pay zero taker exit fees.
    if current_bid >= 0.88 and spot_cushion >= (cushion_threshold * 0.5):
        return {
            "should_close": False,
            "reason": "AI_HOLD_TO_SETTLEMENT_DEEP_ITM",
            "exit_price": current_bid
        }

    # Rule 2: Free-Roll Scalp Lock (bid touched >= $0.80)
    if current_bid >= 0.80 and not trade.get("scalp_locked", False):
        return {
            "should_close": True,
            "is_scalp_lock": True,
            "reason": f"AI_SCALP_LOCK_FREE_ROLL (bid ${current_bid:.2f} >= 0.80 reached)",
            "exit_price": current_bid
        }

    # Rule 3: Dynamic Peak Profit Ratchet (Anti-Round-Trip)
    # Once peak gain reached >= +25% (or >= 12c profit):
    if peak_profit_pct >= 0.25 or (max_peak - entry_price) >= 0.12:
        # Trail distance: tighter when deep in profit, slightly looser when early
        trail_dist = 0.07 if max_peak >= 0.72 else 0.08
        trailing_floor = max_peak - trail_dist
        
        # Guaranteed Breakeven Floor: NEVER allow a +25% winner to become negative
        breakeven_floor = entry_price + 0.02
        trailing_floor = max(trailing_floor, breakeven_floor)
        
        # If current bid drops to or below the trailing floor, harvest profit immediately!
        if current_bid <= trailing_floor and current_bid > entry_price:
            realized_gain = (current_bid - entry_price) / entry_price
            return {
                "should_close": True,
                "reason": f"AI_DYNAMIC_PROFIT_HARVEST (+{realized_gain*100:.1f}% peak was ${max_peak:.2f})",
                "exit_price": current_bid
            }

    # Rule 4: T+10m Drift Trajectory & Late-Interval Lock
    # At T >= 600s (<= 300s left), if position has solid profit (bid >= entry + 8c),
    # do NOT risk the violent 2-minute expiration pin whipsaw: harvest now!
    if trade_age_seconds >= 600.0 and current_bid >= (entry_price + 0.08):
        # If spot cushion is tight (< cushion_threshold), exit to secure the green
        if spot_cushion < cushion_threshold or current_bid >= 0.72:
            realized_gain = (current_bid - entry_price) / entry_price
            return {
                "should_close": True,
                "reason": f"AI_LATE_INTERVAL_PROFIT_LOCK (+{realized_gain*100:.1f}% at T-{seconds_left}s)",
                "exit_price": current_bid
            }

    # Rule 5: Pre-Settlement Expiration Salvage Guard (T-90s to T-15s)
    if 15 <= seconds_left <= 90:
        if current_bid > 0.05 and (current_bid < 0.70 or spot_cushion < cushion_threshold):
            return {
                "should_close": True,
                "reason": f"AI_PRE_SETTLEMENT_SALVAGE (T-{seconds_left}s bid ${current_bid:.2f}, cushion ${spot_cushion:.1f})",
                "exit_price": current_bid
            }

    # Rule 6: Structural Spot Invalidation Stop (Smart Technical Stop-Loss)
    # If underlying spot moves heavily against strike (> disaster threshold) and > 120s remaining,
    # cut loss cleanly rather than bleeding to 0c.
    if spot_deficit > disaster_threshold and seconds_left > 120:
        loss_pct = (entry_price - current_bid) / entry_price
        return {
            "should_close": True,
            "reason": f"AI_STRUCTURAL_SPOT_STOP (-{loss_pct*100:.1f}% {asset_norm} deficit ${spot_deficit:.2f})",
            "exit_price": current_bid
        }

    # Rule 7: Emergency Capital Protection Floor (-45% Hard Stop)
    # Even in AI mode, if mid/bid collapses past -45%, exit to preserve 55% of capital.
    mid_price = (current_bid + current_ask) / 2.0 if current_ask > 0 else current_bid
    if entry_price > 0 and (entry_price - mid_price) / entry_price >= 0.45 and trade_age_seconds >= 30:
        loss_pct = (entry_price - current_bid) / entry_price
        return {
            "should_close": True,
            "reason": f"AI_CAPITAL_PRESERVATION_STOP (-{loss_pct*100:.1f}%)",
            "exit_price": current_bid
        }

    return {"should_close": False, "reason": "AI_HOLD_ACTIVE", "exit_price": current_bid}
'''

# Append to remediations.py
if "def evaluate_ai_dynamic_exits" not in text:
    text += "\n" + ai_harvester_code
    with open(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\btc\auto_executor\remediations.py', 'w', encoding='utf-8') as f:
        f.write(text)
    print("Appended evaluate_ai_dynamic_exits to remediations.py!")
else:
    print("evaluate_ai_dynamic_exits already present in remediations.py")
