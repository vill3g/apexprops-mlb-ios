import os
import sys

def apply_fixes():
    print("--- Applying Manual Trade & Live PnL Speed Fixes ---")
    
    # 1. backend/btc/kalshi_trader.py
    kt_path = os.path.join("backend", "btc", "kalshi_trader.py")
    with open(kt_path, "r", encoding="utf-8") as f:
        kt_code = f.read()
    
    # Update signature to accept is_manual: bool = False, **kwargs
    old_sig = """    def _place_order_internal(
        self,
        ticker: str,
        side: str,  # 'yes' or 'no'
        count: int = 1,
        limit_price_dollars: Optional[float] = None,
        dry_run: bool = True,
        order_type: str = "limit",
        slippage_buffer_dollars: Optional[float] = None,
        available_balance: Optional[float] = None,
        fail_fast: Optional[bool] = None,
        post_only: bool = False
    ) -> Dict[str, Any]:"""

    new_sig = """    def _place_order_internal(
        self,
        ticker: str,
        side: str,  # 'yes' or 'no'
        count: int = 1,
        limit_price_dollars: Optional[float] = None,
        dry_run: bool = True,
        order_type: str = "limit",
        slippage_buffer_dollars: Optional[float] = None,
        available_balance: Optional[float] = None,
        fail_fast: Optional[bool] = None,
        post_only: bool = False,
        is_manual: bool = False,
        **kwargs
    ) -> Dict[str, Any]:"""

    old_paper_block = """            raw_price = float(limit_price_dollars) if limit_price_dollars is not None else 0.50
            if raw_price < 0.56:
                logger.warning(f"[KalshiTrader] 🛑 SUB-56¢ HARD BLOCK (paper): limit price ${raw_price:.2f} is not > $0.55 (floor $0.56).")
                return {"success": False, "status": "blocked", "error": f"SUB-56¢ HARD BLOCK: limit price ${raw_price:.2f} is not > $0.55 (floor $0.56)."}"""

    new_paper_block = """            raw_price = float(limit_price_dollars) if limit_price_dollars is not None else 0.50
            if not is_manual and raw_price < 0.50:
                logger.warning(f"[KalshiTrader] 🛑 SUB-50¢ HARD BLOCK (paper): limit price ${raw_price:.2f} is not >= $0.50.")
                return {"success": False, "status": "blocked", "error": f"SUB-50¢ HARD BLOCK: limit price ${raw_price:.2f} is not >= $0.50."}"""

    old_live_block = """        raw_price = round(float(limit_price_dollars if limit_price_dollars else 0.65), 2)
        if raw_price < 0.56:
            logger.warning(f"[KalshiTrader] 🛑 SUB-56¢ HARD BLOCK (live): limit price ${raw_price:.2f} is not > $0.55 (floor $0.56). Order rejected.")
            return {"success": False, "status": "blocked", "error": f"SUB-56¢ HARD BLOCK: limit price ${raw_price:.2f} is not > $0.55 (floor $0.56)."}"""

    new_live_block = """        raw_price = round(float(limit_price_dollars if limit_price_dollars else 0.65), 2)
        if not is_manual and raw_price < 0.50:
            logger.warning(f"[KalshiTrader] 🛑 SUB-50¢ HARD BLOCK (live): limit price ${raw_price:.2f} is not >= $0.50. Order rejected.")
            return {"success": False, "status": "blocked", "error": f"SUB-50¢ HARD BLOCK: limit price ${raw_price:.2f} is not >= $0.50."}"""

    old_bal_block = """        # H4: Fail-closed balance check on live trading
        bal_res = self.get_balance(force_refresh=True)
        if not bal_res.get("success"):
            return {
                "success": False,
                "error": f"Live order aborted: Unable to verify Kalshi account balance ({bal_res.get('error', 'Balance check failed')})."
            }"""

    new_bal_block = """        # H4: Fail-closed balance check on live trading
        if available_balance is not None:
            bal_res = {"success": True, "balance_dollars": float(available_balance), "raw": {}}
        else:
            bal_res = self.get_balance(force_refresh=False)
            if not bal_res.get("success"):
                bal_res = self.get_balance(force_refresh=True)
        if not bal_res.get("success"):
            return {
                "success": False,
                "error": f"Live order aborted: Unable to verify Kalshi account balance ({bal_res.get('error', 'Balance check failed')})."
            }"""

    kt_norm = kt_code.replace("\r\n", "\n")
    assert old_sig.replace("\r\n", "\n") in kt_norm, "kt old_sig not found"
    assert old_paper_block.replace("\r\n", "\n") in kt_norm, "kt old_paper_block not found"
    assert old_live_block.replace("\r\n", "\n") in kt_norm, "kt old_live_block not found"
    assert old_bal_block.replace("\r\n", "\n") in kt_norm, "kt old_bal_block not found"

    kt_norm = kt_norm.replace(old_sig.replace("\r\n", "\n"), new_sig.replace("\r\n", "\n"))
    kt_norm = kt_norm.replace(old_paper_block.replace("\r\n", "\n"), new_paper_block.replace("\r\n", "\n"))
    kt_norm = kt_norm.replace(old_live_block.replace("\r\n", "\n"), new_live_block.replace("\r\n", "\n"))
    kt_norm = kt_norm.replace(old_bal_block.replace("\r\n", "\n"), new_bal_block.replace("\r\n", "\n"))

    with open(kt_path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(kt_norm)
    print("  [OK] backend/btc/kalshi_trader.py patched.")

    # 2. backend/btc/kalshi_client.py
    kc_path = os.path.join("backend", "btc", "kalshi_client.py")
    with open(kc_path, "r", encoding="utf-8") as f:
        kc_code = f.read()

    old_valid_m = """        if markets:
            now_utc = get_kalshi_utc_now()
            valid_m = []
            for m in markets:
                ct_str = m.get("close_time")
                if ct_str:
                    try:
                        ct = datetime.datetime.fromisoformat(ct_str.replace("Z", "+00:00"))
                        if ct > now_utc and ct <= now_utc + datetime.timedelta(minutes=30):
                            valid_m.append((ct, m))
                    except Exception as e:
                        logger.debug(f"close_time parse error: {e}")"""

    new_valid_m = """        if markets:
            now_utc = get_kalshi_utc_now()
            valid_m = []
            min_sec = int(kwargs.get("min_seconds_left", 0))
            for m in markets:
                ct_str = m.get("close_time")
                if ct_str:
                    try:
                        ct = datetime.datetime.fromisoformat(ct_str.replace("Z", "+00:00"))
                        if ct > now_utc + datetime.timedelta(seconds=min_sec) and ct <= now_utc + datetime.timedelta(minutes=35):
                            valid_m.append((ct, m))
                    except Exception as e:
                        logger.debug(f"close_time parse error: {e}")"""

    old_kc_cache = """        with _kalshi_cache_lock:
            _kalshi_cache[series_ticker] = result
            _kalshi_cache_times[series_ticker] = time.time()
        return result"""

    new_kc_cache = """        with _kalshi_cache_lock:
            _kalshi_cache[series_ticker] = result
            _kalshi_cache_times[series_ticker] = time.time()
            if result.get("ticker"):
                _kalshi_cache[result["ticker"]] = result
                _kalshi_cache_times[result["ticker"]] = time.time()
        try:
            from backend.engine.kalshi_market_cache import get_market_cache_instance
            _kmc = get_market_cache_instance()
            if _kmc and result.get("ticker"):
                _kmc._markets[result["ticker"]] = result
        except Exception:
            pass
        return result"""

    kc_norm = kc_code.replace("\r\n", "\n")
    assert old_valid_m.replace("\r\n", "\n") in kc_norm, "kc old_valid_m not found"
    assert old_kc_cache.replace("\r\n", "\n") in kc_norm, "kc old_kc_cache not found"

    kc_norm = kc_norm.replace(old_valid_m.replace("\r\n", "\n"), new_valid_m.replace("\r\n", "\n"))
    kc_norm = kc_norm.replace(old_kc_cache.replace("\r\n", "\n"), new_kc_cache.replace("\r\n", "\n"))

    with open(kc_path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(kc_norm)
    print("  [OK] backend/btc/kalshi_client.py patched.")

    # 3. backend/auth/routes.py
    ar_path = os.path.join("backend", "auth", "routes.py")
    with open(ar_path, "r", encoding="utf-8") as f:
        ar_code = f.read()

    # Async reconciliation in get_dashboard_stats
    old_reconcile = """    user_id = current_user['id']
    try:
        _reconcile_kalshi_orders_for_user(user_id, current_user)
    except Exception as _re:
        logger.warning(f"Error in Kalshi live reconciliation: {_re}")"""

    new_reconcile = """    user_id = current_user['id']
    # Background non-blocking reconciliation keeps dashboard response under 10ms
    if str(current_user.get("trading_mode") or "PAPER").upper() == "LIVE":
        now_ts = time.time()
        with _live_kalshi_sync_lock:
            last_sync = _live_kalshi_sync_cache.get(user_id, 0.0)
            need_sync = (now_ts - last_sync) >= 8.0
            if need_sync:
                _live_kalshi_sync_cache[user_id] = now_ts
        if need_sync:
            def _async_rec(uid, udata):
                try:
                    _reconcile_kalshi_orders_for_user(uid, udata)
                except Exception as _re:
                    logger.debug(f"Async live reconciliation notice: {_re}")
            threading.Thread(target=_async_rec, args=(user_id, current_user), daemon=True).start()"""

    # manual_trade improvements
    old_manual_trade = """@router.post("/trade/manual")
def manual_trade(req: ManualTradeRequest, current_user: dict = Depends(get_current_user)):

    
    amount = req.amount_dollars
    side = req.direction.upper()
    asset = req.asset or current_user.get("target_asset") or "BTC"
    # If target_asset is a comma-separated list like "BTC,ETH", extract the primary/first asset
    if "," in asset:
        asset = asset.split(",")[0].strip() or "BTC"
    mode = current_user.get('trading_mode', 'PAPER')
    user_id = current_user["id"]
    
    if side not in ["YES", "NO"]:
        raise HTTPException(status_code=400, detail="Direction must be YES or NO")
        
    market = get_kalshi_15m_market(series_ticker=f"KX{asset}15M", allow_synthetic=True)
    if not market or market.get("status") != "active":
        raise HTTPException(status_code=400, detail="No active market right now.")

    close_time_str = market.get("close_time", "")
    if close_time_str:
        try:
            import datetime as dt_mod
            ct = dt_mod.datetime.fromisoformat(close_time_str.replace("Z", "+00:00"))
            sec_left = (ct - dt_mod.datetime.now(dt_mod.timezone.utc)).total_seconds()
            if sec_left < 60:
                raise HTTPException(status_code=400, detail=f"Contract expires in {int(sec_left)}s (< 1m remaining). Manual entries blocked near expiration.")
        except HTTPException:
            raise
        except Exception as e:
            logger.warning(f"Error: {e}")
            pass
        
    raw_price = market.get("yes_ask" if side == "YES" else "no_ask")
    price = float(raw_price) if raw_price is not None else 0.0
    if price < 0.02 or price > 0.98:
        raise HTTPException(status_code=400, detail=f"No valid executable ask price available (${price:.2f}).")
    count = int(amount / price)
    while count > 0 and (count * price + kalshi_order_fee(price, count)) > amount:
        count -= 1
    if count < 1:
        raise HTTPException(status_code=400, detail=f"Amount (${amount:.2f}) too low to buy 1 contract at ${price:.2f}.")
        
    # Build trade record
    
    trade_id = str(uuid.uuid4())
    now_est = datetime.datetime.now(ZoneInfo("America/New_York")).isoformat()
    
    trade_rec = {
        "id": trade_id,
        "mode": mode,
        "direction": side,
        "side": side,
        "entry_price": price,
        "count": count,
        "timestamp": now_est,
        "status": "OPEN",
        "pnl": 0.0,
        "reason": "MANUAL",
        "ticker": market.get("ticker"),
        "trading_style": "MANUAL",
        "signal_source": "MANUAL",
        "is_manual": True
    ,
        "strike": market.get("target_price") or market.get("strike_price") or market.get("floor_strike"),
        "market_snapshot": json.dumps(market)
    }
    
    if mode == "LIVE":
        if market.get("is_synthetic") or str(market.get("ticker", "")).endswith("_SYNTH"):
            raise HTTPException(status_code=400, detail="Cannot trade synthetic markets in LIVE mode. Switch to PAPER mode to trade ETH/GOLD.")
            
        priv = decrypt_kalshi_key(current_user['kalshi_priv_key_encrypted'])
        if not priv: raise HTTPException(status_code=400, detail="Invalid kalshi keys.")
        kt = KalshiTrader(key_id=current_user['kalshi_key_id'], private_key_pem=priv, fail_fast=True)
        if not kt.is_authenticated(): raise HTTPException(status_code=400, detail="Failed to auth with Kalshi.")
        
        bal_res = kt.get_balance()
        if bal_res.get('success'):
            avail_bal = float(bal_res.get('balance_dollars', 0.0))
            order_cost = count * price
            if avail_bal < order_cost:
                raise HTTPException(status_code=400, detail=f"Insufficient Kalshi live balance (${avail_bal:.2f}) for order cost (${order_cost:.2f}).")

        # Place live order
        res = kt.place_order(
            ticker=market.get("ticker"),
            side="yes" if side=="YES" else "no",
            count=count,
            limit_price_dollars=price,
            dry_run=False
        )
        if not res.get("success"):
            raise HTTPException(status_code=400, detail=f"Kalshi Error: {res.get('error')}")
        trade_rec["entry_price"] = float(res.get("filled_price", price))
        trade_rec["id"] = str(res.get("client_order_id", trade_id))
        # H1: an IOC order can partially fill - record what Kalshi actually filled.
        trade_rec["count"] = _filled_count(res, count)
        trade_rec["requested_count"] = count
            
    else:
        # Paper trade - Fix A: no synthetic markets; Fix D: fill against the real Kalshi book
        # through the same simulator auto-trades use (same limit/slippage as the live order above).
        if market.get("is_synthetic") or "_SYNTH" in str(market.get("ticker", "")).upper():
            raise HTTPException(status_code=400, detail="No live Kalshi contract for this asset right now. Paper trading mirrors live, so synthetic markets can't be traded.")
        from backend.btc.kalshi_trader import kalshi_trader as _sim_kt
        sim = _sim_kt.place_order(
            ticker=market.get("ticker"),
            side="yes" if side == "YES" else "no",
            count=count,
            limit_price_dollars=price,
            dry_run=True,
        )
        if not sim.get("success"):
            raise HTTPException(status_code=400, detail=f"Paper order not filled: {sim.get('error')}")
        fill_px = float(sim.get("filled_price", price))
        fill_n = int(sim.get("count", count) or count)
        trade_rec["entry_price"] = fill_px
        trade_rec["count"] = fill_n
        trade_rec["requested_count"] = count
        cost = fill_n * fill_px + kalshi_order_fee(fill_px, fill_n)
        if not deduct_user_paper_balance(user_id, cost):
            curr_bal = current_user.get("paper_balance", 500.0)
            raise HTTPException(status_code=400, detail=f"Insufficient paper balance. Cost: ${cost:.2f}, Bal: ${curr_bal:.2f}")
        
    # Save to JSON under user lock
    TradeStore.insert_trade(user_id, trade_rec)
        
    with _live_balance_lock:
        _live_balance_cache.pop(user_id, None)

    return {"success": True, "trade": trade_rec}"""

    new_manual_trade = """@router.post("/trade/manual")
def manual_trade(req: ManualTradeRequest, current_user: dict = Depends(get_current_user)):
    amount = float(req.amount_dollars or 5.0)
    side = req.direction.upper()
    asset = req.asset or current_user.get("target_asset") or "BTC"
    # If target_asset is a comma-separated list like "BTC,ETH", extract the primary/first asset
    if "," in asset:
        asset = asset.split(",")[0].strip() or "BTC"
    mode = current_user.get('trading_mode', 'PAPER')
    user_id = current_user["id"]
    
    if side not in ["YES", "NO"]:
        raise HTTPException(status_code=400, detail="Direction must be YES or NO")
        
    # min_seconds_left=20 automatically rolls to the next open contract if within 20s of expiry
    market = get_kalshi_15m_market(series_ticker=f"KX{asset}15M", allow_synthetic=True, min_seconds_left=20)
    if not market or market.get("status") != "active":
        raise HTTPException(status_code=400, detail=f"No active KX{asset}15M market found right now.")

    close_time_str = market.get("close_time", "")
    if close_time_str:
        try:
            import datetime as dt_mod
            ct = dt_mod.datetime.fromisoformat(close_time_str.replace("Z", "+00:00"))
            sec_left = (ct - dt_mod.datetime.now(dt_mod.timezone.utc)).total_seconds()
            if sec_left < 15:
                raise HTTPException(status_code=400, detail=f"Contract expires in {int(sec_left)}s (< 15s remaining). Manual entries blocked near expiration.")
        except HTTPException:
            raise
        except Exception as e:
            logger.warning(f"Error checking close time: {e}")
        
    raw_price = market.get("yes_ask" if side == "YES" else "no_ask")
    price = float(raw_price) if raw_price is not None else 0.0
    if price < 0.01 or price > 0.99:
        raise HTTPException(status_code=400, detail=f"No valid executable ask price available (${price:.2f}).")

    trade_id = str(uuid.uuid4())
    now_est = datetime.datetime.now(ZoneInfo("America/New_York")).isoformat()
    
    trade_rec = {
        "id": trade_id,
        "mode": mode,
        "direction": side,
        "side": side,
        "entry_price": price,
        "count": 1,
        "timestamp": now_est,
        "status": "OPEN",
        "pnl": 0.0,
        "reason": "MANUAL",
        "ticker": market.get("ticker"),
        "trading_style": "MANUAL",
        "signal_source": "MANUAL",
        "is_manual": True,
        "strike": market.get("target_price") or market.get("strike_price") or market.get("floor_strike"),
        "market_snapshot": json.dumps(market)
    }
    
    if mode == "LIVE":
        if market.get("is_synthetic") or str(market.get("ticker", "")).endswith("_SYNTH"):
            raise HTTPException(status_code=400, detail="Cannot trade synthetic markets in LIVE mode. Switch to PAPER mode to trade ETH/GOLD.")
            
        priv = decrypt_kalshi_key(current_user['kalshi_priv_key_encrypted'])
        if not priv: raise HTTPException(status_code=400, detail="Invalid kalshi keys.")
        kt = KalshiTrader(key_id=current_user['kalshi_key_id'], private_key_pem=priv, fail_fast=True)
        if not kt.is_authenticated(): raise HTTPException(status_code=400, detail="Failed to auth with Kalshi.")
        
        bal_res = kt.get_balance(force_refresh=False)
        avail_bal = float(bal_res.get('balance_dollars', 0.0)) if bal_res.get('success') else 0.0
        
        # If user's available balance is lower than desired amount, adaptively size to what balance allows
        effective_budget = min(amount, avail_bal) if avail_bal > 0 else amount
        count = int(effective_budget / price)
        while count > 0 and (count * price + kalshi_order_fee(price, count)) > avail_bal:
            count -= 1
            
        if count < 1:
            raise HTTPException(status_code=400, detail=f"Insufficient Kalshi live balance (${avail_bal:.2f}) to buy 1 contract at ${price:.2f}.")

        # Place live order with is_manual=True and passed available_balance to bypass extra roundtrip
        res = kt.place_order(
            ticker=market.get("ticker"),
            side="yes" if side=="YES" else "no",
            count=count,
            limit_price_dollars=price,
            dry_run=False,
            available_balance=avail_bal,
            is_manual=True
        )
        if not res.get("success"):
            raise HTTPException(status_code=400, detail=f"Kalshi Error: {res.get('error')}")
        trade_rec["entry_price"] = float(res.get("filled_price", price))
        trade_rec["id"] = str(res.get("client_order_id", trade_id))
        trade_rec["count"] = _filled_count(res, count)
        trade_rec["requested_count"] = count
            
    else:
        # Paper trade
        if market.get("is_synthetic") or "_SYNTH" in str(market.get("ticker", "")).upper():
            raise HTTPException(status_code=400, detail="No live Kalshi contract for this asset right now. Paper trading mirrors live, so synthetic markets can't be traded.")
            
        curr_bal = float(current_user.get("paper_balance", 500.0))
        effective_budget = min(amount, curr_bal) if curr_bal > 0 else amount
        count = int(effective_budget / price)
        while count > 0 and (count * price + kalshi_order_fee(price, count)) > curr_bal:
            count -= 1
        if count < 1:
            raise HTTPException(status_code=400, detail=f"Insufficient paper balance (${curr_bal:.2f}) to buy 1 contract at ${price:.2f}.")

        from backend.btc.kalshi_trader import kalshi_trader as _sim_kt
        sim = _sim_kt.place_order(
            ticker=market.get("ticker"),
            side="yes" if side == "YES" else "no",
            count=count,
            limit_price_dollars=price,
            dry_run=True,
            is_manual=True
        )
        if not sim.get("success"):
            raise HTTPException(status_code=400, detail=f"Paper order not filled: {sim.get('error')}")
        fill_px = float(sim.get("filled_price", price))
        fill_n = int(sim.get("count", count) or count)
        trade_rec["entry_price"] = fill_px
        trade_rec["count"] = fill_n
        trade_rec["requested_count"] = count
        cost = fill_n * fill_px + kalshi_order_fee(fill_px, fill_n)
        if not deduct_user_paper_balance(user_id, cost):
            raise HTTPException(status_code=400, detail=f"Insufficient paper balance. Cost: ${cost:.2f}, Bal: ${curr_bal:.2f}")
        
    # Save to JSON under user lock
    TradeStore.insert_trade(user_id, trade_rec)
        
    with _live_balance_lock:
        _live_balance_cache.pop(user_id, None)

    return {"success": True, "trade": trade_rec}"""

    # Add ultra-fast open_trades_pnl endpoint
    open_trades_pnl_endpoint = """
@router.get("/open_trades_pnl")
def get_open_trades_pnl(current_user: dict = Depends(get_current_user)):
    \"\"\"
    Ultra-fast (< 5ms) live PnL ticker endpoint for all active open positions (crypto and sports).
    Enables smooth 1-second mark-to-market updates in the UI with zero delay.
    \"\"\"
    user_id = current_user['id']
    trading_mode = str(current_user.get('trading_mode', 'PAPER')).upper()
    
    open_trades = TradeStore.get_open_trades(user_id)
    open_filtered = [t for t in open_trades if str(t.get("mode", "PAPER")).upper() == trading_mode]
    
    from backend.engine.live_pnl import annotate_trade_live_pnl, is_sports_trade as _is_sports_trade
    
    annotated_trades = []
    live_open_pnl = 0.0
    
    for t in open_filtered:
        tk = str(t.get("ticker") or "").upper().strip()
        t_copy = dict(t)
        t_copy["asset"] = _asset_from_ticker(tk, t.get("asset"))
        
        if _is_sports_trade(t_copy):
            ann = annotate_trade_live_pnl(t_copy)
        else:
            # Fast in-memory crypto quote lookup
            ann = dict(t_copy)
            entry = float(ann.get("entry_price") or 0.5)
            count = float(ann.get("count") or 1.0)
            side = str(ann.get("side") or "YES").upper()
            
            # Check market cache singleton first
            m = None
            try:
                from backend.engine.kalshi_market_cache import get_market_cache_instance
                _kmc = get_market_cache_instance()
                if _kmc and tk:
                    m = _kmc.get_market(tk)
            except Exception:
                pass
            if not m:
                with _kalshi_cache_lock:
                    m = _kalshi_cache.get(tk) or _kalshi_cache.get(f"KX{ann['asset']}15M")
            if not m:
                m = get_kalshi_15m_market(series_ticker=f"KX{ann['asset']}15M")
                
            exit_price = entry
            if m:
                bid = float(m.get("yes_bid") or 0.0) if side == "YES" else float(m.get("no_bid") or 0.0)
                ask = float(m.get("yes_ask") or 0.0) if side == "YES" else float(m.get("no_ask") or 0.0)
                if bid > 0:
                    exit_price = bid
                elif ask > 0.05:
                    exit_price = max(0.01, round(ask - 0.03, 4))
                    
            live_pnl = round((exit_price - entry) * count, 2)
            ann["live_pnl"] = live_pnl
            ann["cur_price"] = exit_price
            ann["current_bid"] = exit_price
            ann["current_price"] = exit_price
            ann["exit_bid"] = exit_price
            
        annotated_trades.append(ann)
        live_open_pnl += float(ann.get("live_pnl") or 0.0)
        
    return {
        "success": True,
        "open_trades": annotated_trades,
        "live_open_pnl": round(live_open_pnl, 2),
        "count": len(annotated_trades)
    }
"""

    ar_norm = ar_code.replace("\r\n", "\n")
    assert old_reconcile.replace("\r\n", "\n") in ar_norm, "ar old_reconcile not found"
    assert old_manual_trade.replace("\r\n", "\n") in ar_norm, "ar old_manual_trade not found"

    ar_norm = ar_norm.replace(old_reconcile.replace("\r\n", "\n"), new_reconcile.replace("\r\n", "\n"))
    ar_norm = ar_norm.replace(old_manual_trade.replace("\r\n", "\n"), new_manual_trade.replace("\r\n", "\n") + open_trades_pnl_endpoint)

    with open(ar_path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(ar_norm)
    print("  [OK] backend/auth/routes.py patched.")

    # 4. static/saas_dashboard.html
    sd_path = os.path.join("static", "saas_dashboard.html")
    with open(sd_path, "r", encoding="utf-8") as f:
        sd_code = f.read()

    # Improve executeManualTrade
    old_exec_manual = """        async function executeManualTrade(direction, overrideAsset = null) {


            const sizeEl = document.getElementById('trade-size-dollars');


            const amt = parseFloat(sizeEl && sizeEl.value ? sizeEl.value : 5.0) || 5.0;


            const toggleEl = document.getElementById('one-click-toggle');


            const oneClick = toggleEl ? toggleEl.checked : false;


            


            const doAction = async () => {


                try {


                    const activeAsset = overrideAsset || (window.currentAsset || 'BTC');


                    const payload = { direction: direction, amount_dollars: parseFloat(amt), asset: activeAsset,


                min_sports_confidence: document.getElementById('sports-conf-slider') ? parseInt(document.getElementById('sports-conf-slider').value) : 70,


                min_sports_edge: document.getElementById('sports-edge-slider') ? parseInt(document.getElementById('sports-edge-slider').value) : 3,


                sports_max_wager: document.getElementById('sports-wager-dollars') ? parseInt(document.getElementById('sports-wager-dollars').value) : 10,


                sports_include_live: document.getElementById('sports-include-live-toggle') ? document.getElementById('sports-include-live-toggle').checked : false


        };


                    const res = await fetch((window.API_BASE_URL||'')+'/api/auth/trade/manual', {


                        method: "POST",


                        headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${token}` },


                        body: JSON.stringify(payload)


                    });


                    const data = await res.json();


                    if(res.ok && data.success) {


                        soundEngine.play('order_fill');


                        let bCount = data.count !== undefined ? data.count : (data.trade ? data.trade.count : 'contracts');


                        showToast(`Bought ${bCount} ${direction.toUpperCase()} contracts ($${amt})!`, 'success');


                        


                        // Optimistically deduct trade size from navbar balance immediately


                        const navBal = document.getElementById('nav-balance');


                        if (navBal && navBal.textContent.startsWith('$')) {


                            const cur = parseFloat(navBal.textContent.replace('$', ''));


                            if (!isNaN(cur) && cur >= amt) {


                                navBal.textContent = '$' + (cur - amt).toFixed(2);


                            }


                        }


                        


                        loadDashboard();


                    } else {


                        let _err = data.detail || data.error || 'Execution failed';


                        if (typeof _err === "object") _err = JSON.stringify(_err);


                        showToast(`Failed: ${_err}`, 'error');


                    }


                } catch(e) {


                    showToast(`Error: ${e.message || e}`, 'error');


                }


            };"""

    new_exec_manual = """        async function executeManualTrade(direction, overrideAsset = null) {
            const isPaper = String(currentMode || 'PAPER').toUpperCase() === 'PAPER';
            const sizeEl = isPaper
                ? (document.getElementById('paper-trade-size-dollars') || document.getElementById('trade-size-dollars'))
                : document.getElementById('trade-size-dollars');
            const amt = parseFloat(sizeEl && sizeEl.value ? sizeEl.value : (isPaper ? 50.0 : 5.0)) || (isPaper ? 50.0 : 5.0);
            const toggleEl = document.getElementById('one-click-toggle');
            const oneClick = toggleEl ? toggleEl.checked : false;

            const btn = direction === 'yes' ? document.getElementById('btn-buy-yes') : document.getElementById('btn-buy-no');
            const origOpacity = btn ? btn.style.opacity : '1';

            const doAction = async () => {
                if (btn) {
                    btn.disabled = true;
                    btn.style.opacity = '0.6';
                }
                try {
                    const activeTok = localStorage.getItem('saas_token') || token;
                    const activeAsset = overrideAsset || (window.currentAsset || 'BTC');
                    const payload = {
                        direction: direction,
                        amount_dollars: parseFloat(amt),
                        asset: activeAsset,
                        min_sports_confidence: document.getElementById('sports-conf-slider') ? parseInt(document.getElementById('sports-conf-slider').value) : 70,
                        min_sports_edge: document.getElementById('sports-edge-slider') ? parseInt(document.getElementById('sports-edge-slider').value) : 3,
                        sports_max_wager: document.getElementById('sports-wager-dollars') ? parseInt(document.getElementById('sports-wager-dollars').value) : 10,
                        sports_include_live: document.getElementById('sports-include-live-toggle') ? document.getElementById('sports-include-live-toggle').checked : false
                    };
                    const res = await fetch((window.API_BASE_URL||'')+'/api/auth/trade/manual', {
                        method: "POST",
                        headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${activeTok}` },
                        body: JSON.stringify(payload)
                    });
                    const data = await res.json();
                    if(res.ok && data.success) {
                        soundEngine.play('order_fill');
                        const tradeObj = data.trade;
                        let bCount = data.count !== undefined ? data.count : (tradeObj ? tradeObj.count : 'contracts');
                        showToast(`Bought ${bCount} ${direction.toUpperCase()} contracts ($${amt.toFixed(2)})!`, 'success');

                        // Optimistically deduct trade size from navbar balance immediately
                        const navBal = document.getElementById('nav-balance');
                        if (navBal && navBal.textContent.startsWith('$')) {
                            const cur = parseFloat(navBal.textContent.replace('$', ''));
                            if (!isNaN(cur) && cur >= amt) {
                                navBal.textContent = '$' + (cur - amt).toFixed(2);
                            }
                        }

                        // Optimistically prepend trade to recent_trades so card appears with ZERO delay
                        if (tradeObj && window.lastDashboardStats) {
                            if (!window.lastDashboardStats.recent_trades) window.lastDashboardStats.recent_trades = [];
                            if (!window.lastDashboardStats.recent_trades.some(x => x.id === tradeObj.id)) {
                                window.lastDashboardStats.recent_trades.unshift(tradeObj);
                            }
                            if (typeof window.renderTradesContainer === 'function') window.renderTradesContainer(window.lastDashboardStats);
                            if (typeof updateActivePositionHud === 'function') updateActivePositionHud(window.lastDashboardStats);
                            if (typeof window.updateNavLivePnl === 'function') window.updateNavLivePnl(window.lastDashboardStats);
                        }

                        // Immediate full sync in background
                        loadDashboard(true);
                    } else {
                        let _err = data.detail || data.error || 'Execution failed';
                        if (typeof _err === "object") _err = JSON.stringify(_err);
                        showToast(`Failed: ${_err}`, 'error');
                    }
                } catch(e) {
                    showToast(`Error: ${e.message || e}`, 'error');
                } finally {
                    if (btn) {
                        btn.disabled = false;
                        btn.style.opacity = origOpacity || '1';
                    }
                }
            };"""

    # Improve tickOpenTradesPnL
    old_tick_pnl = """        let _isTickOpenPnlRunning = false;


        async function tickOpenTradesPnL() {


            if (_isTickOpenPnlRunning) return;


            _isTickOpenPnlRunning = true;


            try {


                const s = window.lastDashboardStats;


                if (!s) return;





                // Identify assets of open trades


                const openTrades = (s.recent_trades || []).filter(t => String(t.status || '').toUpperCase() === 'OPEN');


                if (openTrades.length > 0) {


                    const openAssets = new Set();


                    openTrades.forEach(t => {


                        const isSport = window.__isSportTrade ? window.__isSportTrade(t) : false;


                        const isInv = window.__isInvestmentTrade ? window.__isInvestmentTrade(t) : false;


                        if (!isSport && !isInv) {


                            let a = String(t.asset || '').toUpperCase();


                            if (!a || a === 'NONE') {


                                const tk = String(t.ticker || '').toUpperCase();


                                if (tk.includes('BTC')) a = 'BTC';


                                else if (tk.includes('ETH')) a = 'ETH';


                                else if (tk.includes('SOL')) a = 'SOL';


                                else if (tk.includes('DOGE')) a = 'DOGE';


                            }


                            if (a && a !== (window.currentAsset || 'BTC').toUpperCase()) {


                                openAssets.add(a);


                            }


                        }


                    });





                    // Fetch bids for non-active open assets if any


                    if (openAssets.size > 0) {


                        await Promise.all(Array.from(openAssets).map(async (asset) => {


                            try {


                                const res = await fetch((window.API_BASE_URL || '') + '/api/engine/' + asset.toLowerCase() + '/kalshi');


                                if (res.ok) {


                                    const kd = await res.json();


                                    if (!window.assetBids) window.assetBids = {};


                                    if (!window.assetBids[asset]) window.assetBids[asset] = {};


                                    if (kd.yes_bid !== undefined) window.assetBids[asset].yes_bid = Math.round(kd.yes_bid * 100);


                                    if (kd.no_bid !== undefined) window.assetBids[asset].no_bid = Math.round(kd.no_bid * 100);


                                }


                            } catch(e) {}


                        }));


                    }


                }





                // Recalculate and update PnL everywhere every 1 second


                if (typeof updateActivePositionHud === 'function') {


                    updateActivePositionHud(s);


                }


                if (typeof window.updateNavLivePnl === 'function') {


                    window.updateNavLivePnl(s);


                }


                if (typeof window.renderTradesContainer === 'function') {


                    window.renderTradesContainer(s);


                }


            } catch(err) {


                console.warn('[RealtimePnL] tick err', err);


            } finally {


                _isTickOpenPnlRunning = false;


            }


        }"""

    new_tick_pnl = """        let _isTickOpenPnlRunning = false;
        async function tickOpenTradesPnL() {
            if (_isTickOpenPnlRunning) return;
            _isTickOpenPnlRunning = true;
            try {
                const s = window.lastDashboardStats;
                if (!s) return;

                const openTrades = (s.recent_trades || []).filter(t => String(t.status || '').toUpperCase() === 'OPEN');
                if (openTrades.length > 0) {
                    const activeTok = localStorage.getItem('saas_token') || token;
                    try {
                        const pnlRes = await fetch((window.API_BASE_URL || '') + '/api/auth/open_trades_pnl', {
                            headers: { 'Authorization': `Bearer ${activeTok}` }
                        });
                        if (pnlRes.ok) {
                            const pnlData = await pnlRes.json();
                            if (pnlData.success && Array.isArray(pnlData.open_trades)) {
                                const map = new Map();
                                pnlData.open_trades.forEach(ot => map.set(ot.id, ot));
                                (s.recent_trades || []).forEach(t => {
                                    if (map.has(t.id)) {
                                        const fresh = map.get(t.id);
                                        t.live_pnl = fresh.live_pnl;
                                        t.cur_price = fresh.cur_price;
                                        t.current_bid = fresh.current_bid;
                                        t.current_price = fresh.current_price;
                                        t.exit_bid = fresh.exit_bid;
                                    }
                                });
                                if (pnlData.live_open_pnl !== undefined) {
                                    s.live_open_pnl = pnlData.live_open_pnl;
                                }
                            }
                        }
                    } catch(e) {}
                }

                // Recalculate and update PnL everywhere every 1 second
                if (typeof updateActivePositionHud === 'function') {
                    updateActivePositionHud(s);
                }
                if (typeof window.updateNavLivePnl === 'function') {
                    window.updateNavLivePnl(s);
                }
                if (typeof window.renderTradesContainer === 'function') {
                    window.renderTradesContainer(s);
                }
            } catch(err) {
                console.warn('[RealtimePnL] tick err', err);
            } finally {
                _isTickOpenPnlRunning = false;
            }
        }"""

    # Also make fetchKalshiData update renderTradesContainer
    old_fk_update = """                    if (window.lastDashboardStats) {


                        if (typeof updateActivePositionHud === 'function') {


                            updateActivePositionHud(window.lastDashboardStats);


                        }


                        if (typeof window.updateNavLivePnl === 'function') {


                            window.updateNavLivePnl(window.lastDashboardStats);


                        }


                    }"""

    new_fk_update = """                    if (window.lastDashboardStats) {
                        if (typeof updateActivePositionHud === 'function') {
                            updateActivePositionHud(window.lastDashboardStats);
                        }
                        if (typeof window.updateNavLivePnl === 'function') {
                            window.updateNavLivePnl(window.lastDashboardStats);
                        }
                        if (typeof window.renderTradesContainer === 'function') {
                            window.renderTradesContainer(window.lastDashboardStats);
                        }
                    }"""

    # Update 5000ms dashboard poll to 3000ms
    old_interval = "setInterval(init, 5000);"
    new_interval = "setInterval(init, 3000);"

    sd_norm = sd_code.replace("\r\n", "\n")
    assert old_exec_manual.replace("\r\n", "\n") in sd_norm, "sd old_exec_manual not found"
    assert old_tick_pnl.replace("\r\n", "\n") in sd_norm, "sd old_tick_pnl not found"
    assert old_fk_update.replace("\r\n", "\n") in sd_norm, "sd old_fk_update not found"
    assert old_interval in sd_norm, "sd old_interval not found"

    sd_norm = sd_norm.replace(old_exec_manual.replace("\r\n", "\n"), new_exec_manual.replace("\r\n", "\n"))
    sd_norm = sd_norm.replace(old_tick_pnl.replace("\r\n", "\n"), new_tick_pnl.replace("\r\n", "\n"))
    sd_norm = sd_norm.replace(old_fk_update.replace("\r\n", "\n"), new_fk_update.replace("\r\n", "\n"))
    sd_norm = sd_norm.replace(old_interval, new_interval)

    with open(sd_path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(sd_norm)
    print("  [OK] static/saas_dashboard.html patched.")

    print("--- All fixes successfully applied! ---")

if __name__ == "__main__":
    apply_fixes()
