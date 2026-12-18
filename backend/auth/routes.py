import datetime
import datetime as dt_mod
import io
import json
import logging
import math
import os
import re
import sqlite3
import threading
import time
from typing import Dict, Optional
import uuid
from zoneinfo import ZoneInfo

import requests.exceptions
from fastapi import APIRouter, Body, Cookie, Depends, File, Header, HTTPException, Query, Request, Response, UploadFile
from starlette.concurrency import run_in_threadpool

from backend.btc.fees import kalshi_order_fee, net_pnl
from backend.btc.kalshi_trader import KalshiTrader, filled_count as _filled_count

logger = logging.getLogger(__name__)


def _parse_iso_epoch(val: str) -> float:
    s = str(val).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    return datetime.datetime.fromisoformat(s).timestamp()

from pydantic import BaseModel, Field, field_validator


class CloseTradeRequest(BaseModel):
    action: Optional[str] = None


class TradingModeRequest(BaseModel):
    mode: str
    universe: Optional[str] = None

class ManualTradeRequest(BaseModel):
    direction: str
    amount_dollars: float
    asset: Optional[str] = None

class ForceMLTradeRequest(BaseModel):
    asset: Optional[str] = None
    bypass_momentum: Optional[bool] = False

class ReverseTradeRequest(BaseModel):
    asset: Optional[str] = None

class UserConfigRequest(BaseModel):
    trade_size_dollars: Optional[float] = Field(None, ge=1.0, le=250.0)
    paper_trade_size_dollars: Optional[float] = Field(None, ge=1.0, le=250.0)
    compounding_enabled: Optional[bool] = None
    compounding_max_dollars: Optional[float] = Field(None, ge=1.0, le=500.0)
    compounding_reset: Optional[bool] = None
    stop_loss_pct: Optional[float] = None
    stop_loss_enabled: Optional[bool] = None
    one_click_trade: Optional[bool] = None
    auto_force_trade: Optional[bool] = None
    target_asset: Optional[str] = None
    trading_style: Optional[str] = None
    signal_source: Optional[str] = None
    take_profit_pct: Optional[float] = None
    take_profit_enabled: Optional[bool] = None
    max_daily_trades: Optional[int] = None
    max_daily_risk: Optional[float] = None
    trailing_stop_enabled: Optional[bool] = None
    trailing_stop_activation_pct: Optional[float] = None
    trailing_stop_distance_pct: Optional[float] = None
    eth_exit_override: Optional[bool] = None
    btc_model_choice: Optional[str] = None
    eth_model_choice: Optional[str] = None
    eth_take_profit_pct: Optional[float] = None
    eth_take_profit_enabled: Optional[bool] = None
    eth_stop_loss_pct: Optional[float] = None
    eth_stop_loss_enabled: Optional[bool] = None
    eth_trailing_stop_enabled: Optional[bool] = None
    eth_trailing_stop_activation_pct: Optional[float] = None
    eth_trailing_stop_distance_pct: Optional[float] = None
    second_entry_enabled: Optional[bool] = None
    second_entry_max_ask: Optional[float] = None
    reentry_after_stop_loss: Optional[bool] = None
    model_choice: Optional[str] = None
    train_window: Optional[int] = None
    regularization_c: Optional[float] = None
    class_weight: Optional[str] = None
    xgb_estimators: Optional[int] = None
    xgb_max_depth: Optional[int] = None
    ai_enabled: Optional[bool] = None
    crypto_ai_enabled: Optional[bool] = None
    sports_ai_enabled: Optional[bool] = None
    investments_ai_enabled: Optional[bool] = None
    trading_universe: Optional[str] = None

    @field_validator("trading_universe")
    @classmethod
    def validate_trading_universe(cls, v):
        if v is not None:
            from backend.database.models import _normalize_trading_universe
            return _normalize_trading_universe(v)
        return v
    min_sports_confidence: Optional[float] = None
    min_sports_edge: Optional[float] = None
    sports_max_wager: Optional[float] = None
    sports_trade_size_dollars: Optional[float] = None
    sports_trade_size: Optional[float] = None
    sports_include_live: Optional[bool] = None
    sports_active_leagues: Optional[str] = None
    sports_min_price: Optional[float] = None
    sports_max_price: Optional[float] = None
    sports_max_daily_trades: Optional[int] = None
    sports_max_open_trades: Optional[int] = None
    sports_max_daily_risk: Optional[float] = None
    sports_tp_enabled: Optional[bool] = None
    sports_tp_pct: Optional[float] = None
    sports_use_kelly: Optional[bool] = None
    sports_market_types: Optional[str] = None
    sports_active_props: Optional[str] = None
    sports_sport_config: Optional[str] = None
    sports_strategy: Optional[str] = None
    sports_max_parlay_legs: Optional[int] = None
    # Investments Universe Settings
    investments_trade_size_dollars: Optional[float] = None
    investments_paper_trade_size_dollars: Optional[float] = None
    investments_asset_classes: Optional[str] = None
    investments_watchlist: Optional[str] = None
    investments_strategy: Optional[str] = None
    investments_min_confidence: Optional[float] = None
    investments_min_rvol: Optional[float] = None
    investments_max_daily_trades: Optional[int] = None
    investments_max_open_positions: Optional[int] = None
    investments_max_daily_risk: Optional[float] = None
    investments_stock_tp_pct: Optional[float] = None
    investments_stock_sl_pct: Optional[float] = None
    investments_option_tp_pct: Optional[float] = None
    investments_option_sl_pct: Optional[float] = None
    investments_trailing_stop_enabled: Optional[bool] = None
    investments_trailing_stop_pct: Optional[float] = None
    investments_eod_auto_flatten: Optional[bool] = None
    investments_extended_hours: Optional[bool] = None
    investments_allow_fractional: Optional[bool] = None
    investments_options_delta_target: Optional[float] = None
    investments_options_dte_window: Optional[str] = None
    investments_options_max_spread_pct: Optional[float] = None
    investments_options_min_oi: Optional[int] = None
    investments_use_kelly: Optional[bool] = None
    rh_auth_mode: Optional[str] = None
    rh_account_type: Optional[str] = None
    xgb_learning_rate: Optional[float] = None
    ignore_pass_technical: Optional[bool] = None
    one_shot_ai: Optional[bool] = None
    trading_mode: Optional[str] = None
    edge_gate_enabled: Optional[bool] = None
    min_edge_cents: Optional[float] = None
    notify_trade_results: Optional[bool] = None
    notify_market_trends: Optional[bool] = None
    use_kelly_criterion: Optional[bool] = None
    atr_risk_enabled: Optional[bool] = None
    gemini_every_interval_enabled: Optional[bool] = None
    eit_enabled_assets: Optional[str] = None
    pure_ai_mode: Optional[bool] = None
    execute_opposite: Optional[bool] = None
    ai_dynamic_exits_enabled: Optional[bool] = None
    eit_pullback_sniper_enabled: Optional[bool] = None
    eit_sniper_max_wait_minutes: Optional[int] = None
    regime_mode: Optional[str] = None
    chop_engine_enabled: Optional[bool] = None
    chop_take_profit_cents: Optional[float] = None

class ExchangeTransferRequest(BaseModel):
    source_exchange: int = 0
    destination_exchange: int = 2
    amount_dollars: float

from typing import Optional

from backend.auth.security import (INVITE_CODE, create_jwt_token,
                                   decode_jwt_token, encrypt_kalshi_key,
                                   hash_password, verify_password)
from backend.database.models import (create_user, deduct_user_paper_balance,
                                     get_all_active_users, get_user_by_id,
                                     get_user_by_username,
                                     update_user_kalshi_keys,
                                     is_manual_entry, bot_style_from_reason,
                                     update_user_config, update_user_edge_gate,
                                     update_user_ai_enabled, credit_user_paper_balance,
                                     reset_user_paper_balance_and_pnl,
                                     copy_user_settings)

from backend.core.registry import get_auto_executor
from backend.btc.analysis_cache import get_cached_btc_analysis
from backend.database.trade_store import TradeStore as _TS
from backend.database.models import DATA_DIR, get_db_connection
from backend.core.push_notifications import vapid_public_key
from backend.core.push_notifications import save_subscription
from backend.core.push_notifications import has_subscription, send_web_push
router = APIRouter(prefix="/api/auth", tags=["auth"])

USERNAME_PATTERN = r"^[A-Za-z0-9_.-]{3,32}$"   # letters, numbers, _ . - (no HTML/script)


class RegisterRequest(BaseModel):
    username: str
    password: str
    invite_code: str

class LoginRequest(BaseModel):
    username: str
    password: str

class ResetPasswordRequest(BaseModel):
    new_password: str

class UpdateKeysRequest(BaseModel):
    key_id: str
    private_key: str

def get_current_user(
    authorization: Optional[str] = Header(None),
    saas_token: Optional[str] = Cookie(None)
):
    token = None
    if authorization and authorization.startswith("Bearer "):
        parts = authorization.split(" ")
        if len(parts) > 1:
            candidate = parts[1].strip()
            if candidate and candidate not in ("null", "undefined", "None"):
                token = candidate
    if not token and saas_token:
        token = saas_token

    if not token:
        raise HTTPException(status_code=401, detail="Unauthorized")
    payload = decode_jwt_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    user = get_user_by_id(payload['user_id'])
    if not user:
        raise HTTPException(status_code=401, detail="User no longer exists")
    if not user.get("is_active", 1):
        raise HTTPException(status_code=403, detail="This account has been disabled.")
    return user


def _set_auth_cookie(response: Response, token: str, request: Optional[Request] = None):
    # Detect if connection is HTTPS (direct, forwarded, or Cloudflare visitor)
    is_https = False
    if request:
        proto = request.headers.get("x-forwarded-proto", "").lower()
        cf_visitor = request.headers.get("cf-visitor", "")
        if request.url.scheme == "https" or proto == "https" or '"scheme":"https"' in cf_visitor:
            is_https = True

    response.set_cookie(
        key="saas_token",
        value=token,
        max_age=60 * 60 * 24 * 90,  # 90 days persistent session
        path="/",
        samesite="lax",
        secure=is_https,
        httponly=True  # Protected against XSS exfiltration
    )

@router.post("/register")
def register(req: RegisterRequest, response: Response, request: Request):
    import hmac as _hmac
    if not INVITE_CODE or not _hmac.compare_digest(str(req.invite_code or ""), INVITE_CODE):
        raise HTTPException(status_code=403, detail="Invalid invite code.")

    if not re.fullmatch(USERNAME_PATTERN, req.username or ""):
        raise HTTPException(status_code=400, detail="Username must be 3-32 characters: letters, numbers, _ . or -")
    
    if len(req.password) < 6:
        raise HTTPException(status_code=400, detail="Password too short.")
        
    hashed = hash_password(req.password)
    user_id = create_user(req.username, hashed)
    if not user_id:
        raise HTTPException(status_code=400, detail="Username already exists.")
        
    token = create_jwt_token(user_id, req.username)
    _set_auth_cookie(response, token, request)
    return {"success": True, "token": token, "username": req.username}

@router.post("/login")
def login(req: LoginRequest, response: Response, request: Request):
    user = get_user_by_username(req.username)
    if not user or not verify_password(req.password, user['password_hash']):
        raise HTTPException(status_code=401, detail="Invalid username or password.")
    if not user.get("is_active", 1):
        raise HTTPException(status_code=403, detail="This account has been disabled.")
        
    token = create_jwt_token(user['id'], user['username'])
    _set_auth_cookie(response, token, request)
    return {
        "success": True, 
        "token": token, 
        "username": user['username'],
        "role": user.get('role', 'user'),
        "is_active": bool(user.get('is_active', 1)),
        "must_reset_password": bool(user.get('must_reset_password', 0))
    }

@router.post("/logout")
def logout_endpoint(
    response: Response,
    authorization: Optional[str] = Header(None),
    saas_token: Optional[str] = Cookie(None)
):
    tokens_to_revoke = []
    if authorization and authorization.startswith("Bearer "):
        parts = authorization.split(" ")
        if len(parts) > 1:
            t = parts[1].strip()
            if t and t.lower() not in ("null", "undefined", "none"):
                tokens_to_revoke.append(t)
    if saas_token:
        st = saas_token.strip()
        if st and st.lower() not in ("null", "undefined", "none") and st not in tokens_to_revoke:
            tokens_to_revoke.append(st)

    for tok in tokens_to_revoke:
        try:
            payload = decode_jwt_token(tok)
            if not payload or not payload.get("user_id"):
                continue
            from backend.auth.security import compute_token_hash
            from backend.database.models import revoke_jwt_token
            h = compute_token_hash(tok)
            revoke_jwt_token(h)
        except Exception as e:
            logger.warning(f"[Logout] Failed to revoke token hash: {e}")

    response.delete_cookie(key="saas_token", path="/", samesite="lax", secure=False, httponly=False)
    response.delete_cookie(key="saas_token", path="/", samesite="lax", secure=True, httponly=True)
    response.delete_cookie(key="saas_token", path="/", samesite="none", secure=True, httponly=True)
    return {"success": True, "message": "Logged out successfully."}

@router.post("/reset-password")
def reset_password_endpoint(
    req: ResetPasswordRequest,
    current_user: dict = Depends(get_current_user)
):
    """Allows authenticated user (including one flagged with must_reset_password) to reset their password."""
    new_pw = req.new_password.strip()
    if len(new_pw) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters long.")
    
    from backend.auth.security import hash_password
    from backend.database.models import update_user_password
    
    hashed = hash_password(new_pw)
    success = update_user_password(current_user["id"], hashed)
    if not success:
        raise HTTPException(status_code=500, detail="Failed to update password.")
    
    return {
        "success": True,
        "message": "Password has been successfully updated. You may now continue to your dashboard."
    }

@router.get("/me")
def get_me(current_user: dict = Depends(get_current_user)):
    has_rh = bool(
        current_user.get('rh_mcp_token_enc') or
        (current_user.get('rh_username_enc') and current_user.get('rh_password_enc')) or
        (current_user.get('rh_api_key_id') and current_user.get('rh_api_private_key_enc'))
    )
    return {
        "success": True, 
        "user_id": current_user['id'],
        "username": current_user['username'],
        "trading_mode": current_user.get("trading_mode", "PAPER"),
        "paper_balance": current_user.get("paper_balance", 500.0),
        "investments_paper_balance": current_user.get("investments_paper_balance", 10000.0),
        "has_kalshi_keys": bool(current_user.get('kalshi_key_id') and current_user.get('kalshi_priv_key_encrypted')),
        "has_robinhood_keys": has_rh,
        "has_robinhood_mcp_token": bool(current_user.get('rh_mcp_token_enc')),
        "rh_mcp_url": current_user.get("rh_mcp_url") or "https://agent.robinhood.com/mcp/trading",
        "rh_auth_mode": current_user.get("rh_auth_mode") or "ROBINHOOD_MCP",
        "rh_account_type": current_user.get("rh_account_type", "CASH"),
        "trading_universe": current_user.get("trading_universe", "CRYPTO"),
        "profile_pic": current_user.get("profile_pic")
    }

@router.post("/keys")
def update_keys(req: UpdateKeysRequest, current_user: dict = Depends(get_current_user)):
    pem_str = req.private_key
    if '\n' not in pem_str.strip() and ('BEGIN RSA PRIVATE KEY' in pem_str or 'BEGIN PRIVATE KEY' in pem_str):
        s = pem_str.replace('-----BEGIN RSA PRIVATE KEY-----', 'BEGIN_RSA')
        s = s.replace('-----END RSA PRIVATE KEY-----', 'END_RSA')
        s = s.replace('-----BEGIN PRIVATE KEY-----', 'BEGIN_PK')
        s = s.replace('-----END PRIVATE KEY-----', 'END_PK')
        s = s.replace(' ', '')
        if 'BEGIN_RSA' in s:
            start_marker, end_marker = 'BEGIN_RSA', 'END_RSA'
            real_start, real_end = '-----BEGIN RSA PRIVATE KEY-----', '-----END RSA PRIVATE KEY-----'
        else:
            start_marker, end_marker = 'BEGIN_PK', 'END_PK'
            real_start, real_end = '-----BEGIN PRIVATE KEY-----', '-----END PRIVATE KEY-----'
            
        start_idx = s.find(start_marker) + len(start_marker)
        end_idx = s.find(end_marker)
        b64_data = s[start_idx:end_idx]
        lines = [real_start]
        for i in range(0, len(b64_data), 64):
            lines.append(b64_data[i:i+64])
        lines.append(real_end)
        lines.append('')
        pem_str = '\n'.join(lines)
        
    encrypted_priv = encrypt_kalshi_key(pem_str)
    update_user_kalshi_keys(current_user['id'], req.key_id, encrypted_priv)
    return {"success": True, "message": "Keys securely updated."}


class UpdateRobinhoodCredentialsRequest(BaseModel):
    auth_mode: Optional[str] = "ROBINHOOD_MCP"  # "ROBINHOOD_MCP", "ROBIN_STOCKS", or "OFFICIAL_API"
    username: Optional[str] = None
    password: Optional[str] = None
    totp_secret: Optional[str] = None
    api_key_id: Optional[str] = None
    api_private_key: Optional[str] = None
    mcp_url: Optional[str] = "https://agent.robinhood.com/mcp/trading"
    mcp_token: Optional[str] = None
    account_type: Optional[str] = "CASH"

@router.post("/robinhood-keys")
def update_robinhood_keys(
    req: UpdateRobinhoodCredentialsRequest,
    current_user: dict = Depends(get_current_user)
):
    from backend.auth.security import encrypt_kalshi_key
    from backend.database.models import save_user_robinhood_credentials

    user_id = current_user["id"]
    u_enc = encrypt_kalshi_key(req.username.strip()) if req.username else None
    p_enc = encrypt_kalshi_key(req.password.strip()) if req.password else None
    totp_enc = encrypt_kalshi_key(req.totp_secret.strip().replace(" ", "").upper()) if req.totp_secret else None
    key_id = req.api_key_id.strip() if req.api_key_id else None
    priv_enc = encrypt_kalshi_key(req.api_private_key.strip()) if req.api_private_key else None
    mcp_url_val = (req.mcp_url or "https://agent.robinhood.com/mcp/trading").strip()
    mcp_tok_enc = encrypt_kalshi_key(req.mcp_token.strip()) if req.mcp_token else None

    save_user_robinhood_credentials(
        user_id=user_id,
        username_enc=u_enc,
        password_enc=p_enc,
        totp_secret_enc=totp_enc,
        api_key_id=key_id,
        api_private_key_enc=priv_enc,
        mcp_url=mcp_url_val,
        mcp_token_enc=mcp_tok_enc,
        auth_mode=req.auth_mode or "ROBINHOOD_MCP",
        account_type=req.account_type or "CASH"
    )

    return {
        "success": True,
        "message": "Robinhood credentials securely encrypted and stored.",
        "auth_mode": req.auth_mode or "ROBINHOOD_MCP",
        "mcp_url": mcp_url_val,
        "account_type": req.account_type or "CASH",
        "has_credentials": True
    }

@router.get("/robinhood-status")
def get_robinhood_status(current_user: dict = Depends(get_current_user)):
    has_rh = bool(
        current_user.get('rh_mcp_token_enc') or
        (current_user.get('rh_username_enc') and current_user.get('rh_password_enc')) or
        (current_user.get('rh_api_key_id') and current_user.get('rh_api_private_key_enc'))
    )
    return {
        "success": True,
        "connected": has_rh,
        "has_mcp_token": bool(current_user.get('rh_mcp_token_enc')),
        "mcp_url": current_user.get("rh_mcp_url") or "https://agent.robinhood.com/mcp/trading",
        "auth_mode": current_user.get("rh_auth_mode") or "ROBINHOOD_MCP",
        "account_type": current_user.get("rh_account_type", "CASH"),
        "paper_balance": float(current_user.get("investments_paper_balance", 10000.0)),
        "trading_mode": current_user.get("trading_mode", "PAPER")
    }



_live_balance_cache = {} # user_id -> (timestamp, balance_dollars, portfolio_value)
_live_balance_lock = threading.Lock()
_live_balance_refreshing = set()
_kalshi_cache = {}
_kalshi_cache_lock = threading.Lock()

_live_kalshi_sync_cache = {} # user_id -> timestamp
_live_kalshi_sync_lock = threading.Lock()

def _reconcile_kalshi_orders_for_user(user_id: int, current_user: dict):
    """
    Syncs external / manual Kalshi orders and open positions into TradeStore
    so direct trades placed on Kalshi show up seamlessly in the dashboard.
    Cached for 8 seconds to prevent API rate limits.
    """
    if str(current_user.get("trading_mode") or "PAPER").upper() != "LIVE":
        return
    if not current_user.get("kalshi_key_id") or not current_user.get("kalshi_priv_key_encrypted"):
        return

    now_ts = time.time()
    with _live_kalshi_sync_lock:
        last_sync = _live_kalshi_sync_cache.get(user_id, 0.0)
        if (now_ts - last_sync) < 8.0:
            return
        _live_kalshi_sync_cache[user_id] = now_ts

    try:
        priv = decrypt_kalshi_key(current_user["kalshi_priv_key_encrypted"])
        if not priv:
            return
        kt = KalshiTrader(key_id=current_user["kalshi_key_id"], private_key_pem=priv, fail_fast=True)
        if not kt.is_authenticated():
            return

        from backend.btc.kalshi_trader import BASE_URL
        orders_res = kt.session.get(
            f"{BASE_URL}/trade-api/v2/portfolio/orders?limit=30",
            headers=kt._sign_headers("GET", "/trade-api/v2/portfolio/orders"),
            timeout=5.0
        )
        if orders_res.status_code != 200:
            return
        orders = orders_res.json().get("orders", [])
        if not orders:
            return

        pos_res = kt.get_positions(fail_fast=True)
        open_pos_map = {}
        if pos_res.get("success", True) and isinstance(pos_res.get("positions"), list):
            open_pos_map = {
                p.get("ticker"): p
                for p in pos_res["positions"]
                if float(p.get("position_fp") or 0.0) != 0.0
            }

        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT id, entry_price, count, status, ticker, timestamp, raw_json FROM trades WHERE user_id = ?", (user_id,))
            db_rows = {}
            db_ids = set()
            db_cids = set()
            db_trades_list = []
            for row in cursor.fetchall():
                r_id, r_ep, r_cnt, r_stat, r_tk, r_ts, r_raw = row
                db_rows[r_id] = {"entry_price": r_ep, "count": r_cnt, "status": r_stat, "ticker": r_tk, "raw_json": r_raw}
                db_ids.add(r_id)
                # Parse raw_json for existing order_id or client_order_id
                r_meta = {}
                if r_raw:
                    try:
                        r_meta = json.loads(r_raw)
                        if r_meta.get("order_id"):
                            db_ids.add(r_meta["order_id"])
                        if r_meta.get("client_order_id"):
                            db_cids.add(r_meta["client_order_id"])
                    except Exception:
                        pass
                # Helper for approximate timestamp matching
                r_epoch = 0.0
                if isinstance(r_ts, (int, float)):
                    r_epoch = float(r_ts)
                elif isinstance(r_ts, str):
                    try:
                        r_epoch = _parse_iso_epoch(r_ts)
                    except Exception:
                        r_epoch = 0.0
                r_settled = 0.0
                try:
                    _sv = r_meta.get("settled_at")
                    if isinstance(_sv, (int, float)):
                        r_settled = float(_sv)
                    elif isinstance(_sv, str) and _sv:
                        r_settled = _parse_iso_epoch(_sv)
                except Exception:
                    r_settled = 0.0
                db_trades_list.append({
                    "id": r_id, "ticker": r_tk, "count": r_cnt, "entry_price": r_ep,
                    "status": r_stat, "epoch": r_epoch, "raw_json": r_raw,
                    "side": str(r_meta.get("side") or "").upper(),
                    "exit_reason": str(r_meta.get("exit_reason") or "").upper(),
                    "settled_epoch": r_settled,
                })
        finally:
            conn.close()

        # Pre-index SELL fills by ticker so we can compute realized PnL on closed BUY orders
        # Keyed by (ticker, side): a sell of NO must never price the exit of a YES position.
        def _order_side(o_):
            ov = str(o_.get("outcome_side") or "").upper()
            return ov if ov in ("YES", "NO") else str(o_.get("side") or "yes").upper()

        def _order_price(o_, side_):
            if side_ == "NO":
                return float(o_.get("no_price_dollars") or 0.0) or (1.0 - float(o_.get("yes_price_dollars") or 0.5))
            return float(o_.get("yes_price_dollars") or 0.0) or (1.0 - float(o_.get("no_price_dollars") or 0.5))

        sell_fills_by_tk = {}
        for o in orders:
            st = str(o.get("status") or "").lower()
            if st in ("canceled", "pending"):
                continue
            act_check = str(o.get("action") or "buy").upper()
            if act_check == "SELL":
                tk_s = o.get("ticker") or ""
                c_s = float(o.get("fill_count_fp") or o.get("initial_count_fp") or 0.0)
                sd_s = _order_side(o)
                p_s = _order_price(o, sd_s)
                if tk_s and c_s > 0:
                    sell_fills_by_tk.setdefault((tk_s, sd_s), []).append((c_s, p_s))

        def _avg_sell_price(tk_lookup: str, side_lookup: str = ""):
            side_lookup = str(side_lookup or "").upper()
            if side_lookup in ("YES", "NO"):
                fills = sell_fills_by_tk.get((tk_lookup, side_lookup)) or []
            else:
                fills = [f for (k_tk, _k_sd), fl in sell_fills_by_tk.items() if k_tk == tk_lookup for f in fl]
            if not fills:
                return None
            tot_c = sum(f[0] for f in fills)
            if tot_c <= 0:
                return None
            return round(sum(f[0] * f[1] for f in fills) / tot_c, 4)

        try:
            from backend.database import order_intents as _oi
            exit_ids = _oi.exit_order_ids()
        except Exception:
            exit_ids = set()

        for o in orders:
            oid = o.get("order_id")
            cid = o.get("client_order_id")
            status = str(o.get("status") or "").lower()
            if status in ("canceled", "pending"):
                continue

            act = str(o.get("action") or "buy").upper()
            # Never insert standalone SELL orders as separate trade rows; SELL orders close existing BUY positions
            if act == "SELL":
                continue

            # Bot exit orders (stop-loss / take-profit / manual close) are reduce-only and close a
            # position; a NO exit is a bid on the YES book, so Kalshi reports it as a YES BUY.
            # They must never become a new "Kalshi Manual Trade" row.
            if o.get("reduce_only") or (cid and cid in exit_ids) or (oid and oid in exit_ids):
                db_ids.add(oid)
                continue

            # Determine order timestamp in epoch seconds
            o_created = o.get("created_time") or ""
            o_epoch = 0.0
            if o_created:
                try:
                    o_epoch = _parse_iso_epoch(o_created)
                except Exception:
                    o_epoch = 0.0

            tk = o.get("ticker") or ""
            count_raw = float(o.get("fill_count_fp") or o.get("initial_count_fp") or 1.0)
            if count_raw <= 0.0:
                continue
            count_val = int(count_raw) if count_raw.is_integer() else round(count_raw, 2)

            # Match against existing trades by ID, client_order_id, or fuzzy ticker+count+timestamp (+/- 180s)
            matched_trade_id = None
            if oid in db_ids:
                matched_trade_id = oid
            elif cid and (cid in db_ids or cid in db_cids):
                matched_trade_id = cid
            else:
                for db_t in db_trades_list:
                    if db_t["ticker"] == tk and abs(float(db_t["count"] or 0) - float(count_val)) < 0.01:
                        if o_epoch > 0 and db_t["epoch"] > 0 and abs(o_epoch - db_t["epoch"]) < 180.0:
                            matched_trade_id = db_t["id"]
                            break

            if matched_trade_id:
                # If matched to existing trade, link order_id if missing and update status if flat
                if tk and tk not in open_pos_map:
                    row_info = db_rows.get(matched_trade_id) or {}
                    upd_fields = {"status": "CLOSED"}
                    _m_side = ""
                    try:
                        _m_side = str(json.loads(row_info.get("raw_json") or "{}").get("side") or "").upper()
                    except Exception:
                        _m_side = ""
                    sell_p = _avg_sell_price(tk, _m_side)
                    if sell_p is not None and row_info.get("entry_price") is not None:
                        ep = float(row_info["entry_price"])
                        cnt = float(row_info.get("count") or 1.0)
                        realized = round((sell_p - ep) * cnt, 2)
                        upd_fields["exit_price"] = sell_p
                        upd_fields["pnl"] = realized
                        upd_fields["pnl_dollars"] = realized
                    if oid:
                        upd_fields["order_id"] = oid
                    TradeStore.update_trade(matched_trade_id, upd_fields, only_if_open=True)
                elif oid:
                    TradeStore.update_trade(matched_trade_id, {"order_id": oid})
                db_ids.add(oid)
                continue

            # In Kalshi V2, outcome_side specifies the true contract side ("no" or "yes")
            outcome_val = str(o.get("outcome_side") or "").upper()
            if outcome_val in ("YES", "NO"):
                side = outcome_val
            else:
                side = str(o.get("side") or "yes").upper()
            count_raw = float(o.get("fill_count_fp") or o.get("initial_count_fp") or 1.0)
            if count_raw <= 0.0:
                continue
            count_val = int(count_raw) if count_raw.is_integer() else round(count_raw, 2)
            price = _order_price(o, side) or 0.5
            created = o.get("created_time") or ""

            # Fallback for exit orders sent before the exit registry existed (or by a path that
            # doesn't register): a BUY of the opposite side on the same market, within 60 seconds
            # of one of our own trades being closed by a stop / take-profit / close, is that exit.
            _is_bot_exit = False
            if o_epoch > 0:
                for db_t in db_trades_list:
                    if (db_t["ticker"] == tk and db_t["side"] in ("YES", "NO") and db_t["side"] != side
                            and str(db_t["status"] or "").upper() == "CLOSED"
                            and any(k in db_t["exit_reason"] for k in ("STOP", "PROFIT", "TRAILING", "CLOSE"))
                            and db_t["settled_epoch"] > 0 and abs(o_epoch - db_t["settled_epoch"]) <= 60.0
                            and abs(float(db_t["count"] or 0) - float(count_val)) < 0.01):
                        _is_bot_exit = True
                        break
            if _is_bot_exit:
                db_ids.add(oid)
                continue

            is_open = (tk in open_pos_map) and (act == "BUY")
            trade_status = "OPEN" if is_open else "CLOSED"

            trade_sport = None
            trade_team = None
            is_mve_combo = "MVE" in tk or "CROSSCATEGORY" in tk
            legs_count = 0
            # If MVE parlay/combo ticker, fetch market to check underlying sports legs
            if is_mve_combo:
                try:
                    mkt_res = kt.session.get(f"{BASE_URL}/trade-api/v2/markets/{tk}", headers=kt._sign_headers("GET", f"/trade-api/v2/markets/{tk}"), timeout=3.0)
                    if mkt_res.status_code == 200:
                        m_obj = mkt_res.json().get("market", {})
                        legs = m_obj.get("mve_selected_legs") or []
                        legs_count = len(legs)
                        sports_found = set()
                        for leg in legs:
                            leg_tk = str(leg.get("event_ticker") or leg.get("market_ticker") or "").upper()
                            for sp in ("NHL", "NFL", "MLB", "NBA", "SOC", "UFC", "TEN"):
                                if sp in leg_tk:
                                    sports_found.add(sp)
                        if len(sports_found) > 1 or legs_count >= 2:
                            trade_sport = "MULTIVARIATE_COMBO"
                        elif len(sports_found) == 1:
                            trade_sport = list(sports_found)[0]
                        else:
                            trade_sport = "MULTIVARIATE_COMBO"

                        if legs_count >= 2:
                            trade_team = f"{legs_count}-Leg Master Combo"
                        else:
                            trade_team = m_obj.get("title") or "Multi-Game Parlay"
                except Exception:
                    trade_sport = "MULTIVARIATE_COMBO"
                    trade_team = "Master Combo Parlay"

            resolved_asset = trade_sport if trade_sport else _asset_from_ticker(tk)
            trade_meta = {"kalshi_order": True, "action": act, "external": True}
            if trade_sport:
                trade_meta["sport"] = trade_sport
                trade_meta["team"] = trade_team or f"{trade_sport} Parlay"
                trade_meta["parlay"] = True
                if legs_count >= 2:
                    trade_meta["legs_count"] = legs_count

            sell_p = None if is_open else _avg_sell_price(tk, side)
            exit_val = None if is_open else (sell_p if sell_p is not None else price)
            pnl_val = 0.0 if (is_open or exit_val is None) else round((exit_val - price) * float(count_val), 2)

            trade_dict = {
                "id": oid,
                "user_id": user_id,
                "ticker": tk,
                "asset": resolved_asset,
                "sport": trade_sport,
                "predicted_team": trade_team,
                "team": trade_team,
                "matchup": f"{legs_count}-Leg Cross-Category Master Combo" if legs_count >= 2 else trade_team,
                "line": f"{legs_count} Legs All-Hit" if legs_count >= 2 else None,
                "side": side,
                "entry_price": price,
                "exit_price": exit_val,
                "count": count_val,
                "pnl": pnl_val,
                "pnl_dollars": pnl_val,
                "status": trade_status,
                "mode": "LIVE",
                "reason": f"Live Kalshi {legs_count}-Leg Combo" if legs_count >= 2 else ("Kalshi Direct Order" if is_open else "Kalshi Manual Trade"),
                "trading_style": "SPORTS_COMBO" if is_mve_combo else ("SPORTS_MANUAL" if trade_sport else "MANUAL_KALSHI"),
                "signal_source": "KALSHI_API",
                "timestamp": created,
                "created_at": created,
                "order_id": oid,
                "metadata": trade_meta
            }
            TradeStore.insert_trade(user_id, trade_dict)
            db_ids.add(oid)
    except Exception as e:
        logger.warning(f"[KalshiReconciler] Error syncing orders for user {user_id}: {e}")

_YES_WORDS = {"ABOVE", "UP", "YES", "BUY YES", "BID YES", "STRONG BULLISH (UP)", "BULLISH (UP)"}
_NO_WORDS = {"BELOW", "DOWN", "NO", "BUY NO", "BID NO", "STRONG BEARISH (DOWN)", "BEARISH (DOWN)"}


def _daily_limit(user):
    try:
        return daily_limit_reason(user, user.get("trading_mode", "PAPER"))
    except Exception as e:
        logger.warning(f"Error: {e}")
        return None


_force_ml_lock = threading.Lock()
_force_ml_last = {}   # user_id -> time of the last accepted FORCE AI request
_user_kt_lock = threading.Lock()
_user_kt_cache = {}   # (user_id, key_id) -> KalshiTrader


def _resolve_crypto_mode(current_user: dict) -> str:
    """Resolve effective CRYPTO trading mode ('LIVE' or 'PAPER') consistently across all execution endpoints."""
    from backend.database.models import get_user_universe_mode
    return str(get_user_universe_mode(current_user, "CRYPTO") or current_user.get("trading_mode") or "PAPER").upper()


def _get_user_kalshi_trader(current_user: dict, err_detail: str = "Invalid kalshi keys.") -> KalshiTrader:
    """Return a cached authenticated KalshiTrader per (user_id, key_id) when unmocked to skip repeat RSA key parsing."""
    uid = current_user["id"]
    key_id = current_user.get("kalshi_key_id")
    enc_priv = current_user.get("kalshi_priv_key_encrypted", "")
    if not key_id or not enc_priv:
        raise HTTPException(status_code=400, detail="No Kalshi credentials linked.")
    is_mocked = getattr(KalshiTrader, "__name__", "") != "KalshiTrader"
    cache_key = (uid, key_id, str(enc_priv)[:16])
    if not is_mocked:
        with _user_kt_lock:
            kt = _user_kt_cache.get(cache_key)
        if kt is not None and kt.is_authenticated():
            return kt
    priv = decrypt_kalshi_key(enc_priv)
    if not priv:
        raise HTTPException(status_code=400, detail=err_detail)
    kt = KalshiTrader(key_id=key_id, private_key_pem=priv, fail_fast=True)
    if not kt.is_authenticated():
        raise HTTPException(status_code=400, detail="Kalshi authentication failed.")
    if not is_mocked:
        with _user_kt_lock:
            _user_kt_cache[cache_key] = kt
    return kt


def _signal_side(direction):
    d = str(direction or "").upper().strip()
    return "yes" if d in _YES_WORDS else ("no" if d in _NO_WORDS else None)


# ── What's New (popup on first open after an update + header bell) ─────────────────
import os as _os

ANNOUNCEMENTS_PATH = _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "announcements.json")
UPDATE_BELL_DAYS = 7          # the bell stays in the header this long after an update
_announcements_cache = {"mtime": None, "updates": []}
_announcements_cache_lock = threading.Lock()

def _load_announcements():
    """Newest first. Re-read whenever the file changes (no restart needed)."""
    try:
        mtime = _os.path.getmtime(ANNOUNCEMENTS_PATH)
        with _announcements_cache_lock:
            if mtime != _announcements_cache["mtime"]:
                with open(ANNOUNCEMENTS_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
                ups = [u for u in (data.get("updates") or []) if isinstance(u, dict) and u.get("id")]
                _announcements_cache.update(mtime=mtime, updates=ups)
            return list(_announcements_cache["updates"])
    except (OSError, ValueError) as e:
        logger.warning(f"[Updates] Could not read announcements.json: {e}")
        with _announcements_cache_lock:
            return list(_announcements_cache["updates"])


class UpdateSeenRequest(BaseModel):
    id: str


@router.get("/updates")
def get_updates(current_user: dict = Depends(get_current_user)):
    ups = _load_announcements()
    if not ups:
        return {"success": True, "latest_id": None, "unread": [], "show_bell": False, "updates": []}
    seen = current_user.get("last_seen_update")
    ids = [u["id"] for u in ups]
    if seen in ids:
        unread = ups[:ids.index(seen)]
    else:
        unread = ups[:1]      # new account or unknown id: just the latest update
    recent = False
    try:
        import datetime as _dt
        age = (_dt.date.today() - _dt.date.fromisoformat(str(ups[0].get("date")))).days
        recent = 0 <= age <= UPDATE_BELL_DAYS
    except (TypeError, ValueError):
        pass
    dismissed = current_user.get("dismissed_update") == ids[0]
    return {"success": True, "latest_id": ids[0], "unread": unread,
            "show_bell": bool(unread) or (recent and not dismissed), "updates": ups[:5]}


@router.post("/updates/seen")
def mark_update_seen(req: UpdateSeenRequest, current_user: dict = Depends(get_current_user)):
    ids = [u["id"] for u in _load_announcements()]
    if req.id not in ids:
        raise HTTPException(status_code=400, detail="Unknown update id.")
    conn = get_db_connection()
    conn.execute("UPDATE users SET last_seen_update = ? WHERE id = ?", (req.id, current_user["id"]))
    conn.commit()
    return {"success": True}


@router.post("/updates/dismiss")
def dismiss_update_bell(req: UpdateSeenRequest, current_user: dict = Depends(get_current_user)):
    """Hide the header bell for this update before its 7 days are up (also marks it read).
    It comes back automatically when a newer update is published."""
    ids = [u["id"] for u in _load_announcements()]
    if req.id not in ids:
        raise HTTPException(status_code=400, detail="Unknown update id.")
    conn = get_db_connection()
    conn.execute("UPDATE users SET last_seen_update = ?, dismissed_update = ? WHERE id = ?",
                 (req.id, req.id, current_user["id"]))
    conn.commit()
    return {"success": True}


_strategy_stats_cache = {"ts": 0.0, "data": None}
_strategy_stats_cache_lock = threading.Lock()
STRATEGY_STATS_DAYS = 30


@router.get("/strategy_stats")
def get_strategy_stats():
    """Real win rate per strategy: closed bot trades of all users over the last 30 days
    (paper and live). Aggregate numbers only, no user data. Cached for 60 s."""


    now = time.time()
    with _strategy_stats_cache_lock:
        if _strategy_stats_cache["data"] and now - _strategy_stats_cache["ts"] < 60:
            return _strategy_stats_cache["data"]
    since = now - STRATEGY_STATS_DAYS * 86400
    stats = {}
    rows = get_db_connection().execute(
        "SELECT raw_json FROM trades WHERE status != 'OPEN' ORDER BY rowid DESC LIMIT 20000").fetchall()
    for (raw,) in rows:
        try:
            t = _json.loads(raw)
        except (TypeError, ValueError):
            continue
        if is_manual_entry(t) or _trade_epoch(t.get("timestamp")) < since:
            continue
        style = bot_style_from_reason(t.get("reason")) or str(t.get("trading_style") or "").upper()
        if not style or style == "MANUAL":
            continue
        pnl = float(t.get("pnl") or 0)
        s = stats.setdefault(style, {"wins": 0, "losses": 0, "pnl": 0.0})
        if pnl > 0:
            s["wins"] += 1
        elif pnl < 0:
            s["losses"] += 1
        s["pnl"] = round(s["pnl"] + pnl, 2)
    for s in stats.values():
        n = s["wins"] + s["losses"]
        s["trades"] = n
        s["win_rate"] = round(100.0 * s["wins"] / n, 1) if n else None
    data = {"success": True, "days": STRATEGY_STATS_DAYS, "styles": stats}
    with _strategy_stats_cache_lock:
        _strategy_stats_cache.update(ts=now, data=data)
    return data


def _entry_rules_ok(ticker, price):
    try:
        from backend.btc.edge_model import check_entry_rules
        return check_entry_rules(ticker, price)
    except Exception:
        return True, ""


@router.get("/my_signal")
def get_my_signal(asset: Optional[str] = Query(None), current_user: dict = Depends(get_current_user)):
    """What the auto-trader sees and will do for THIS user right now, using the same
    forecast (their style + signal source) and the same gates as the trade engine."""

    from backend.btc.kalshi_client import get_kalshi_15m_market
    from backend.btc.auto_executor.saas_broadcaster import SIGNAL_SNAPSHOT_PATH, _snapshot_key

    style = str(current_user.get("trading_style") or "AUTO").upper()
    source = str(current_user.get("signal_source") or "RL_DQN").upper()

    # Multi-asset resolution: support query param `?asset=` or parse comma-separated `target_asset`
    if asset and asset.strip():
        candidate_assets = [asset.strip().upper()]
    else:
        raw_target = str(current_user.get("target_asset") or "BTC").upper().strip()
        candidate_assets = [a.strip() for a in raw_target.split(",") if a.strip()]
        if not candidate_assets or "ALL" in candidate_assets:
            candidate_assets = ["BTC"]
        else:
            candidate_assets = [a for a in candidate_assets if a not in ("SOL", "GOLD", "NDQ")] or ["BTC"]

    primary_asset = candidate_assets[0] if candidate_assets else "BTC"

    out = {
        "success": True,
        "asset": primary_asset,
        "style": style,
        "source": source,
        "action": "WAIT",
        "status": "",
        "bias": "PASS",
        "grade": "PASS",
        "prob_percent": None,
        "edge_cents": None,
        "ask": None,
        "summary": "",
    }

    if not current_user.get("ai_enabled", 1):
        out.update(status="Auto-trade is off", summary="Turn AUTO on to let the bot trade this signal.")
    if source == "RL_SCALPER":
        try:
            from backend.btc.rl_scalper import scalper_live_enabled
            enabled = scalper_live_enabled()
        except Exception as e:
            logger.warning(f"Error: {e}")
            enabled = False
        if not enabled:
            out.update(action="OFF", status="RL Scalper is switched off",
                       summary="The scalper failed its profitability test, so it places no trades. Choose another signal source in Settings.")
            return out

    # Fetch active market for the primary/target asset
    series_ticker = f"KX{primary_asset}15M"
    market = get_kalshi_15m_market(series_ticker=series_ticker) or {}
    ticker = market.get("ticker", "")
    if ticker:
        out["ticker"] = ticker

    # Check Shadow AI / Live Agent Signal Override first for Shadow AI users
    u_model_c = str(current_user.get("model_choice") or "").strip().lower()
    is_shadow_ai_user = u_model_c in ("shadow-ai", "shadow_ai") or bool(current_user.get("pure_ai_mode"))
    if is_shadow_ai_user:
        try:
            from backend.btc.gemini_15m_gate import _AGENT_OVERRIDE_PATH
            if os.path.exists(_AGENT_OVERRIDE_PATH):
                with open(_AGENT_OVERRIDE_PATH, "r", encoding="utf-8") as f:
                    ao_data = json.load(f)

                    # Match by exact ticker, candidate assets, or primary asset
                    ao_entry = None
                    matched_asset = primary_asset
                    if ticker and ticker in ao_data:
                        ao_entry = ao_data[ticker]
                    else:
                        for cand_a in candidate_assets:
                            if cand_a in ao_data:
                                ao_entry = ao_data[cand_a]
                                matched_asset = cand_a
                                break

                    if ao_entry:
                        ts_ao = float(ao_entry.get("timestamp") or 0.0)
                        ttl_ao = float(ao_entry.get("ttl_seconds") or 840.0)
                        if (time.time() - ts_ao) <= ttl_ao:
                            sh_dir = str(ao_entry.get("direction", "PASS")).upper()
                            sh_conf = float(ao_entry.get("confidence", 50.0))
                            sh_reason = str(ao_entry.get("reason", "Shadow AI Momentum Core"))
                            out.update(
                                asset=matched_asset,
                                ticker=ao_entry.get("ticker") or ticker,
                                bias=sh_dir,
                                grade="HIGH" if sh_dir in ("YES", "NO") else "PASS",
                                effective_style="SHADOW_AI",
                                prob_percent=sh_conf if sh_dir in ("YES", "NO") else None,
                                summary=sh_reason,
                                status=f"Shadow AI ({matched_asset}): {sh_reason}",
                                action=("BUY_" + sh_dir) if sh_dir in ("YES", "NO") else "HOLD"
                            )
                            if not current_user.get("ai_enabled", 1):
                                out.update(status="Auto-trade is off", summary="Turn AUTO on to let the bot trade this signal.")
                            return out
        except Exception as _ao_err:
            logger.debug(f"[MySignal] Agent override read error: {_ao_err}")

    try:
        with open(SIGNAL_SNAPSHOT_PATH, "r", encoding="utf-8") as f:
            snap_results = (_json.load(f).get("results") or {})
            # Look up asset-prefixed key first, then candidate assets, then generic key
            snap = snap_results.get(f"{primary_asset}|{_snapshot_key(style, source)}")
            if not snap:
                for cand_a in candidate_assets:
                    cand_snap = snap_results.get(f"{cand_a}|{_snapshot_key(style, source)}")
                    if cand_snap:
                        snap = cand_snap
                        primary_asset = cand_a
                        out["asset"] = primary_asset
                        break
            if not snap:
                snap = snap_results.get(_snapshot_key(style, source))
    except (OSError, ValueError):
        snap = None

    if not snap or (snap.get("ticker") and ticker and snap.get("ticker") != ticker) or (time.time() - float(snap.get("ts", 0)) > 90):
        out.update(asset=primary_asset,
                   status="Waiting for the trading engine",
                   summary=f"No fresh forecast for {primary_asset} yet (the engine refreshes every few seconds while a market is open).")
        return out

    direction = snap.get("direction", "PASS")
    side = _signal_side(direction)
    prob = snap.get("probability_percent")
    out.update(bias=("YES" if side == "yes" else "NO" if side == "no" else "PASS"),
               grade=("PASS" if not side else str(snap.get("conviction_grade") or "").replace(" SETUP", "")),
               effective_style=snap.get("effective_style"),
               catalysts=snap.get("catalysts", [])[:5],
               flow=(snap.get("chart") or {}).get("flow"),
               sec_left=snap.get("sec_left"))
    forced = False
    if not side:
        if current_user.get("auto_force_trade") or current_user.get("one_shot_ai"):
            mp = snap.get("ml_prob")
            try:
                mp = float(mp)
            except (TypeError, ValueError):
                mp = 0.5
            if mp != 0.5:
                side = "yes" if mp > 0.5 else "no"
                prob = max(51.0, (mp if side == "yes" else 1 - mp) * 100.0)
                forced = True
            else:
                side = _signal_side(snap.get("pre_gate_direction"))
                prob = snap.get("pre_gate_prob") or 51.0
                forced = bool(side)
        elif current_user.get("ignore_pass_technical") and "ML MODEL" not in str(snap.get("pre_gate_grade", "")):
            side = _signal_side(snap.get("pre_gate_direction"))
            prob = snap.get("pre_gate_prob") or 60.0
            forced = bool(side)
    out["prob_percent"] = round(float(prob), 1) if (side and prob is not None) else None
    if forced:
        out["bias"] = side.upper()

    if not side:
        out.update(action="PASS", status="No edge. Bot will pass",
                   summary=(snap.get("catalysts") or ["The model has no trade signal for this market."])[0])
        return out

    ask = market.get(f"{side}_ask")
    try:
        ask = float(ask)
    except (TypeError, ValueError):
        ask = None
    if ask:
        out["ask"] = round(ask, 2)
        out["edge_cents"] = calculate_realized_edge_cents(prob, ask)
    label = f"buy {side.upper()}" + (f" at {round(ask * 100)}\u00a2" if ask else "")

    # Same gates as the trade engine (saas_broadcaster)
    sec_left = float(snap.get("sec_left") or 900)
    reason = None
    if not current_user.get("ai_enabled", 1):
        reason = "Auto-trade is off"
    elif sec_left < 180:
        reason = "No new entries in the last 3 minutes"
    elif any(t.get("ticker") == ticker for t in TradeStore.get_recent_trades(current_user["id"], limit=20)):
        reason = "Already traded this market"
    elif _daily_limit(current_user):
        reason = _daily_limit(current_user)
    elif ask is None or ask < 0.15 or ask > 0.85:
        reason = "Price outside the 15\u201385\u00a2 entry range"
    elif not current_user.get("one_shot_ai") and source != "RL_SCALPER" and not _entry_rules_ok(ticker, ask)[0]:
        reason = "Blocked by entry rules: " + _entry_rules_ok(ticker, ask)[1]
    else:
        chart = snap.get("chart") or {}
        strike = float(snap.get("strike") or 0)
        cats = " ".join(snap.get("catalysts", []))
        if chart and strike:
            delta = chart["close"] - strike
            if side == "yes" and delta < -25 and chart["close"] < chart["open"] and chart["ema9"] < chart["ema21"] \
                    and not any(k in cats for k in ("Absorption Hammer", "Oversold Spring", "Bullish Liquidity Sweep")):
                reason = "Blocked: price is below target and trending down"
            elif side == "no" and delta > 25 and chart["close"] > chart["open"] and chart["ema9"] > chart["ema21"] \
                    and not any(k in cats for k in ("Rejection Pin", "Overbought Exhaustion", "Bearish Liquidity Sweep")):
                reason = "Blocked: price is above target and trending up"
    if reason is None and False and out["edge_cents"] is not None:  # EV edge guard removed
        min_edge = float(current_user.get("min_edge_cents", 0.0) or 0.0)
        if out["edge_cents"] <= min_edge:
            reason = (f"edge {out['edge_cents']:+.1f}\u00a2 is not above your {min_edge:.1f}\u00a2 minimum (Edge Guard)")
    if reason:
        out.update(action="HOLD", status=f"Signal {side.upper()}, but {reason[0].lower() + reason[1:]}")
    else:
        warn = " (negative edge after fees)" if (out["edge_cents"] is not None and out["edge_cents"] <= 0) else ""
        out.update(action="BUY_" + side.upper(),
                   status=("Forced by your settings: " if forced else "") + f"Bot will {label}{warn}")
    out["summary"] = (snap.get("catalysts") or [""])[0]
    return out


def _market_result(t):
    try:
        from backend.btc.market_results import get_result
        return get_result(t.get("ticker"), t)
    except Exception as e:
        logger.warning(f"Error: {e}")
        return None


def _market_finished(ticker):
    try:
        from backend.btc.market_results import market_finished
        return market_finished(ticker)
    except Exception as e:
        logger.warning(f"Error: {e}")
        return None


_KNOWN_ASSETS = ("BTC", "ETH", "GOLD", "EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "NDQ", "SOL", "DOGE")
_SPORTS_LIST = ("NFL", "MLB", "NBA", "NHL", "NPB", "KBO", "NPB/KBO", "NPB_KBO", "SOC", "SOCCER", "UFC", "MMA", "TEN", "TENNIS", "SPORTS")
_INVESTMENT_ASSETS = ("INVESTMENTS", "STOCK", "OPTION", "EQUITY")


def _sport_from_ticker(ticker: str) -> Optional[str]:
    tk = str(ticker or "").upper()
    if tk.startswith("KALSHI-"):
        parts = tk.split("-")
        if len(parts) > 1 and parts[1] in _SPORTS_LIST:
            return parts[1]
    for sp in ("NFL", "MLB", "NBA", "NHL", "NPB", "KBO", "SOC", "UFC", "TEN"):
        if f"KX{sp}" in tk or f"-{sp}-" in tk or tk.startswith(f"{sp}-"):
            return sp
    return None


def _asset_from_ticker(ticker, stored=None) -> str:
    """Resolve a trade's asset. 'KXSOL15M-26OCT030530-30' -> 'SOL', 'KXEURUSD15M_SYNTH' -> 'EURUSD', sports tickers -> sport name.
    The ticker's series prefix is the source of truth; a stored asset is used only when the
    ticker can't be parsed; then a substring match; then 'OTHER' (never silently 'BTC')."""
    s = str(stored or "").upper().strip()
    if s in _SPORTS_LIST or s in _KNOWN_ASSETS or s in _INVESTMENT_ASSETS:
        return s
    tk = str(ticker or "").upper()
    if tk.startswith("RH-") or "STOCK" in tk or "OPTION" in tk or "EQUITY" in tk:
        return "INVESTMENTS" 
    sp = _sport_from_ticker(tk)
    if sp:
        return sp
    series = tk.split("-", 1)[0].replace("_SYNTH", "")
    if series.startswith("KX"):
        series = series[2:]
    if series.endswith("15M"):
        series = series[:-3]
    if series in _KNOWN_ASSETS:
        return series
    for a in _KNOWN_ASSETS:
        if a in tk:
            return a
    return "OTHER"


from fastapi import Request
@router.get("/dashboard_stats")
def get_dashboard_stats(request: Request, response: Response, universe: Optional[str] = Query(None), current_user: dict = Depends(get_current_user)):
    
    user_id = current_user['id']
    from backend.database.models import get_user_universe_mode, get_user_universe_ai_enabled
    c_mode = get_user_universe_mode(current_user, "CRYPTO")
    s_mode = get_user_universe_mode(current_user, "SPORTS")
    i_mode = get_user_universe_mode(current_user, "INVESTMENTS")
    c_auto = get_user_universe_ai_enabled(current_user, "CRYPTO")
    s_auto = get_user_universe_ai_enabled(current_user, "SPORTS")
    i_auto = get_user_universe_ai_enabled(current_user, "INVESTMENTS")
    active_univ = (universe or current_user.get("trading_universe") or "CRYPTO").upper().strip()
    trading_mode = get_user_universe_mode(current_user, active_univ)

    # Background non-blocking reconciliation keeps dashboard response under 10ms if any Kalshi universe is LIVE
    if c_mode == "LIVE" or s_mode == "LIVE":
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
            threading.Thread(target=_async_rec, args=(user_id, current_user), daemon=True).start()

    open_trades = TradeStore.get_open_trades(user_id)
    recent = TradeStore.get_recent_trades(user_id, limit=200)
    # S11 fix: skip scanning 5,000 rows for sports trades when viewing CRYPTO or INVESTMENTS mode
    if active_univ not in ("CRYPTO", "INVESTMENTS"):
        try:
            recent = recent + TradeStore.get_recent_sports_trades(user_id, limit=50)
        except Exception:
            pass
    
    trades = []
    seen_ids = set()
    seen_keys = set()
    for t in open_trades + recent:
        tid = t.get("id")
        if not tid or tid in seen_ids:
            continue
        # Also deduplicate by (ticker, side, count, round(entry_price, 2)) for trades placed within 60s
        tk = t.get("ticker")
        side = str(t.get("side") or "").upper()
        cnt = float(t.get("count") or 1.0)
        ep = round(float(t.get("entry_price") or 0.0), 2)
        ts_val = t.get("timestamp") or t.get("created_at") or ""
        ts_epoch = 0
        if isinstance(ts_val, (int, float)):
            ts_epoch = int(ts_val // 60)
        elif isinstance(ts_val, str):
            try:
                ts_epoch = int(_parse_iso_epoch(ts_val) // 60)
            except Exception:
                ts_epoch = 0
        key = (tk, side, cnt, ep, ts_epoch) if (tk and ts_epoch > 0) else None
        if key and key in seen_keys:
            continue
        if key:
            seen_keys.add(key)
        seen_ids.add(tid)
        trades.append(t)
    
    from backend.engine.live_pnl import is_sports_trade as _is_sports_t
    # Filter trades: Sports trades match sports_trading_mode, Crypto trades match crypto_trading_mode
    trades_filtered = []
    for t in trades:
        t_mode = str(t.get("mode", "PAPER")).upper()
        if _is_sports_t(t):
            if t_mode == s_mode:
                trades_filtered.append(t)
        else:
            tk_u = str(t.get("ticker") or "").upper()
            asset_u = str(t.get("asset") or "").upper()
            # Crypto Universe supports both BTC
            if t_mode == c_mode:
                trades_filtered.append(t)
            
    # Segmented all-time universe closed PnLs matching their specific modes
    u_closed_stats = TradeStore.get_universe_closed_stats(user_id)
    crypto_closed_pnl = round(float(u_closed_stats.get(c_mode, {}).get("CRYPTO", {}).get("pnl", 0.0)), 2)
    sports_closed_pnl = round(float(u_closed_stats.get(s_mode, {}).get("SPORTS", {}).get("pnl", 0.0)), 2)
    investments_closed_pnl = round(float(u_closed_stats.get(i_mode, {}).get("INVESTMENTS", {}).get("pnl", 0.0)), 2)

    # All-time stats for the active mode & active universe (e.g. CRYPTO BTC-only, SPORTS, etc.)
    _univ_stats = u_closed_stats.get(str(trading_mode).upper(), {}).get(active_univ, {})
    wins = int(_univ_stats.get("wins", 0))
    losses = int(_univ_stats.get("losses", 0))
    total_pnl = float(_univ_stats.get("pnl", 0.0))

    
    from backend.engine.live_pnl import annotate_trade_live_pnl, is_sports_trade as _is_sports_trade

    # Non-blocking stale-while-revalidate cache so dashboard_stats never stalls on external HTTP calls
    global _open_trade_pnl_cache, _open_trade_pnl_lock, _open_trade_pnl_refreshing
    if "_open_trade_pnl_cache" not in globals():
        _open_trade_pnl_cache = {}
        _open_trade_pnl_lock = threading.Lock()
        _open_trade_pnl_refreshing = set()

    def _annotate_open_trade_nonblocking(trade_dict):
        tid = trade_dict.get("id")
        if not tid:
            return trade_dict
        now_t = time.time()
        cached_val = None
        need_bg = False
        with _open_trade_pnl_lock:
            entry = _open_trade_pnl_cache.get(tid)
            if entry is not None:
                c_ts, c_data = entry
                cached_val = c_data
                if (now_t - c_ts) >= 6.0 and tid not in _open_trade_pnl_refreshing:
                    need_bg = True
                    _open_trade_pnl_refreshing.add(tid)
            elif tid not in _open_trade_pnl_refreshing:
                need_bg = True
                _open_trade_pnl_refreshing.add(tid)
        if need_bg:
            def _bg_ann(_t=dict(trade_dict), _tid=tid):
                try:
                    ann = annotate_trade_live_pnl(_t)
                    with _open_trade_pnl_lock:
                        _open_trade_pnl_cache[_tid] = (time.time(), ann)
                except Exception as _ae:
                    logger.debug(f"[DashboardStats] Background live PnL refresh notice for {_tid}: {_ae}")
                finally:
                    with _open_trade_pnl_lock:
                        _open_trade_pnl_refreshing.discard(_tid)
            threading.Thread(target=_bg_ann, daemon=True, name=f"LivePnlSync-{tid}").start()
        return cached_val if cached_val is not None else trade_dict

    market_by_series = {}
    live_open_pnl = 0.0
    open_paper_value = 0.0
    open_live_value = 0.0

    for t in trades_filtered:
        tk = str(t.get("ticker") or "").upper()
        # Ensure asset is always tagged (derived from the ticker's series)
        t["asset"] = _asset_from_ticker(tk, t.get("asset"))

        if t.get("status") == "OPEN":
            annotated = _annotate_open_trade_nonblocking(t)
            t.update(annotated)
            live_pnl = float(t.get("live_pnl") or 0.0)
            exit_price = float(t.get("exit_bid") or t.get("cur_price") or t.get("entry_price") or 0.5)
            count = float(t.get("count") or 1.0)
            live_open_pnl += live_pnl
            if t.get("mode", "PAPER") == "PAPER":
                open_paper_value += (count * exit_price)
            else:
                open_live_value += (count * exit_price)
            if "live_pnl" not in t:
                t["live_pnl"] = float(t.get("pnl_dollars") or t.get("pnl") or 0.0)

    # IMPORTANT: Keep total_pnl strictly equal to settled/closed PnL!
    # Do NOT add live_open_pnl into total_pnl (open PnL is reported via live_open_pnl).
    settled_pnl = round(total_pnl, 2)
    
    balance_dollars = None
    portfolio_value = 0.0
    if trading_mode == 'PAPER':
        cash_balance = round(float(current_user.get("paper_balance", 500.0)), 2)
        portfolio_value = round(cash_balance + open_paper_value, 2)
        balance_dollars = cash_balance
    elif trading_mode == 'LIVE' and current_user.get('kalshi_key_id') and current_user.get('kalshi_priv_key_encrypted'):
        now_ts = time.time()
        cached_bal = None
        cached_pv = None
        last_known_bal = None
        last_known_pv = None
        should_fetch_bg = False

        with _live_balance_lock:
            if user_id in _live_balance_cache:
                entry = _live_balance_cache[user_id]
                c_ts = entry[0]
                c_bal = entry[1]
                c_pv = entry[2] if len(entry) > 2 else c_bal
                last_known_bal = c_bal
                last_known_pv = c_pv
                if (now_ts - c_ts) < 20.0 and c_bal is not None:
                    cached_bal = c_bal
                    cached_pv = c_pv
                elif user_id not in _live_balance_refreshing:
                    should_fetch_bg = True
                    _live_balance_refreshing.add(user_id)
            elif user_id not in _live_balance_refreshing:
                should_fetch_bg = True
                _live_balance_refreshing.add(user_id)

        if cached_bal is not None:
            balance_dollars = cached_bal
            if cached_pv is not None:
                portfolio_value = cached_pv
        elif last_known_bal is not None:
            balance_dollars = last_known_bal
            if last_known_pv is not None:
                portfolio_value = last_known_pv

        if should_fetch_bg:
            def _bg_fetch_bal(uid=user_id, u_info=dict(current_user)):
                try:
                    priv = decrypt_kalshi_key(u_info['kalshi_priv_key_encrypted'])
                    if priv:
                        kt = KalshiTrader(key_id=u_info['kalshi_key_id'], private_key_pem=priv, fail_fast=True)
                        if kt.is_authenticated():
                            bal = kt.get_balance()
                            if bal.get('success'):
                                cash_bal = round(float(bal.get('balance_dollars', 0.0)), 2)
                                pv = round(cash_bal + float(bal.get('portfolio_value', 0.0)), 2)
                                with _live_balance_lock:
                                    _live_balance_cache[uid] = (time.time(), cash_bal, pv)
                except Exception as _e:
                    logger.warning(f"[Balance] Background live balance fetch failed for user {uid}: {_e}")
                finally:
                    with _live_balance_lock:
                        _live_balance_refreshing.discard(uid)

            threading.Thread(target=_bg_fetch_bal, daemon=True, name=f"LiveBalSync-{user_id}").start()

    total_pnl_pct = 0.0
    if balance_dollars is not None and balance_dollars > 0:
        if trading_mode == 'PAPER':
            base_bal = float(current_user.get("paper_balance", 500.0))
            if base_bal > 0:
                total_pnl_pct = round((total_pnl / base_bal) * 100.0, 2)
        else:
            cost_basis = balance_dollars - total_pnl
            if cost_basis > 0:
                total_pnl_pct = round((total_pnl / cost_basis) * 100.0, 2)
            elif balance_dollars > 0:
                total_pnl_pct = round((total_pnl / balance_dollars) * 100.0, 2)
                
    # S11 fix: cache trades_history.json strikes map by file mtime instead of re-parsing 3+ MB every 3s
    global _global_strikes_mtime_cache, _global_strikes_lock
    if "_global_strikes_mtime_cache" not in globals():
        _global_strikes_mtime_cache = (0.0, {})
        _global_strikes_lock = threading.Lock()
    global_ticker_strikes = {}
    try:
        hist_file = os.path.join(DATA_DIR, "trades_history.json")
        if os.path.exists(hist_file):
            _hf_mtime = os.path.getmtime(hist_file)
            with _global_strikes_lock:
                if _global_strikes_mtime_cache[0] == _hf_mtime:
                    global_ticker_strikes = _global_strikes_mtime_cache[1]
                else:
                    parsed_strikes = {}
                    with open(hist_file, "r", encoding="utf-8") as _hf:
                        _gt = json.load(_hf)
                        for _g in _gt:
                            _gtick = _g.get("ticker")
                            _gstr = _g.get("strike")
                            if _gtick and _gstr:
                                try:
                                    _gnum = float(_gstr)
                                    if not math.isnan(_gnum) and not math.isinf(_gnum) and _gnum > 0:
                                        parsed_strikes[_gtick] = round(_gnum, 2)
                                except (ValueError, TypeError):
                                    pass
                    _global_strikes_mtime_cache = (_hf_mtime, parsed_strikes)
                    global_ticker_strikes = parsed_strikes
    except Exception as _ge:
        logger.debug(f"Failed to load global strikes cache: {_ge}")

    formatted_trades = []
    # Keep separate quotas per universe: high-frequency financial trades (15m BTC)
    # otherwise push every closed sports trade out of the 50-row window.
    if active_univ == "SPORTS":
        _sports_slice = [t for t in trades_filtered if _is_sports_trade(t)][:100]
        _fin_slice = []
    elif active_univ in ("CRYPTO", "INVESTMENTS"):
        _sports_slice = []
        _fin_slice = [t for t in trades_filtered if not _is_sports_trade(t)][:100]
    else:
        _sports_slice = [t for t in trades_filtered if _is_sports_trade(t)][:50]
        _fin_slice = [t for t in trades_filtered if not _is_sports_trade(t)][:50]
    _keep_ids = {id(t) for t in _sports_slice + _fin_slice}
    _cid_step_map = {}
    if _sports_slice:
        try:
            from backend.sports_engine.ladder_manager import _get_connection as _get_lad_conn
            with _get_lad_conn() as _lconn:
                for _sr in _lconn.execute(
                    "SELECT ls.executed_order_id, ls.step_number, lc.ladder_type "
                    "FROM sports_ladder_steps ls "
                    "JOIN sports_ladder_challenge lc ON lc.challenge_id = ls.challenge_id "
                    "WHERE lc.user_id = ? AND ls.executed_order_id IS NOT NULL",
                    (user_id,),
                ).fetchall():
                    _oid = str(_sr["executed_order_id"] or "").strip()
                    if _oid:
                        _cid_step_map[_oid] = (int(_sr["step_number"]), str(_sr["ladder_type"] or "").strip().upper())
        except Exception as _lerr:
            logger.debug(f"Ladder step lookup skipped: {_lerr}")

    for t in [t for t in trades_filtered if id(t) in _keep_ids]:
        # Parse time
        ts = t.get("timestamp")
        iso_str = ""
        time_str = ""
        if isinstance(ts, (int, float)):
            dt_obj = datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc)
            iso_str = dt_obj.isoformat()
            time_str = dt_obj.astimezone(ZoneInfo("America/New_York")).strftime("%I:%M:%S %p")
        elif isinstance(ts, str):
            # e.g. "2026-09-23 01:46:09 AM ET"
            try:
                dt_str = ts.replace(" ET", "").strip()
                if "T" in dt_str:
                    # It's an ISO string, e.g. 2026-09-25T11:45:16
                    dt_obj = datetime.datetime.fromisoformat(dt_str)
                    if dt_obj.tzinfo is None:
                        dt_obj = dt_obj.replace(tzinfo=ZoneInfo("America/New_York"))
                else:
                    dt_obj = datetime.datetime.strptime(dt_str, "%Y-%m-%d %I:%M:%S %p")
                    dt_obj = dt_obj.replace(tzinfo=ZoneInfo("America/New_York"))
                iso_str = dt_obj.isoformat()
                time_str = dt_obj.strftime("%I:%M:%S %p")
            except Exception as e:
                logging.getLogger("routes").warning(f"Failed to parse time string {ts}: {e}")
                time_str = ts
                iso_str = ts
        
        # Parse strike safely
        ticker = t.get("ticker", "")
        strike = t.get("strike") or t.get("strike_price") or t.get("target_price") or t.get("target")

        # Check market_snapshot if strike not directly present
        if not strike and t.get("market_snapshot"):
            ms = t.get("market_snapshot")
            if isinstance(ms, str):
                try:
                    ms = json.loads(ms)
                except Exception:
                    ms = {}
            if isinstance(ms, dict):
                strike = ms.get("target") or ms.get("strike") or ms.get("strike_price")

        # Check global ticker strikes cache
        if not strike and ticker and ticker in global_ticker_strikes:
            strike = global_ticker_strikes[ticker]

        # Fallback to numeric value from ticker only if it looks like a real numeric strike (e.g. KXBTC-87500)
        if not strike and "-" in ticker:
            last_part = ticker.split("-")[-1]
            clean_part = last_part.lstrip("T").lstrip("B")
            try:
                val = float(clean_part)
                # For crypto (BTC), interval minutes like 00, 15, 30, 45 are not strikes
                if val > 500:
                    strike = val
            except (ValueError, TypeError):
                pass

        # Validate that strike is a valid finite positive float, otherwise None
        if strike is not None:
            try:
                strike_num = float(strike)
                if math.isnan(strike_num) or math.isinf(strike_num) or strike_num <= 0:
                    strike = None
                else:
                    strike = round(strike_num, 2)
            except (ValueError, TypeError):
                strike = None
                
        # Parse PNL
        pnl = float(t.get("live_pnl") or 0.0) if t.get("status") == "OPEN" else float(t.get("pnl", 0.0))
        
        # Resolve trading style & exit reason
        style = t.get("trading_style") or ""
        reason = str(t.get("reason", "") or "")
        exit_reason = str(t.get("exit_reason", "") or "")

        # If legacy record placed exit reason into 'reason', separate them
        if not exit_reason and any(k in reason for k in ["MANUAL_CLOSE", "SETTLEMENT", "STOP_LOSS", "TAKE_PROFIT", "TRAILING_STOP"]):
            exit_reason = reason
            reason = "AI_COPY"


        is_manual = is_manual_entry(t)
        if not is_manual and str(style).upper() == "MANUAL":
            style = bot_style_from_reason(reason) or ""   # older bot trades saved as MANUAL
        if not style or style == "None":
            if is_manual:
                style = "MANUAL"
            elif "MOMENTUM" in reason:
                style = "MOMENTUM_SURFER"
            elif "SNIPER" in reason:
                style = "SNIPER"
            elif "AMBUSH" in reason:
                style = "AMBUSH"
            elif "CHOP" in reason:
                style = "CHOP"
            elif "THIRD_ENTRY" in reason or t.get("is_third_entry") or t.get("reentry_index") == 3:
                style = "THIRD_ENTRY"
            elif "SECOND_ENTRY" in reason or t.get("is_second_entry") or t.get("reentry_index") == 2:
                style = "SECOND_ENTRY"
            elif "AUTO_FORCE" in reason or "FORCE" in reason:
                style = "FORCE"
            else:
                style = current_user.get("trading_style", "AUTO")

        # Resolve signal source
        source = t.get("signal_source") or ""
        if not is_manual and str(source).upper() in ("MANUAL", "REVERSAL"):
            source = ""
        if not source or source == "None" or str(source).upper() == "REVERSAL":
            if is_manual:
                source = "MANUAL"
            elif "TECHNICAL" in reason:
                source = "TECHNICAL_ONLY"
            elif "SWARM" in reason or "ENSEMBLE" in reason:
                source = "SWARM"
            elif "RL_DQN" in reason or "DQN" in reason:
                source = "RL_DQN"
            elif "AI_SIGNAL" in reason or "AI_COPY" in reason:
                source = current_user.get("signal_source", "BLEND")
            else:
                source = current_user.get("signal_source", "BLEND")
        
        # Resolve probability percent / edge
        prob_pct = t.get("probability_percent")
        if prob_pct is None:
            if t.get("confidence") is not None:
                prob_pct = float(t["confidence"])
            elif t.get("predicted_probability") is not None:
                prob_pct = round(float(t["predicted_probability"]) * 100.0, 1)
            elif t.get("ml_prob") is not None:
                mp = float(t["ml_prob"])
                prob_pct = round(max(mp, 1.0 - mp) * 100.0, 1)
            elif t.get("market_snapshot"):
                ms = t.get("market_snapshot")
                if isinstance(ms, str):
                    try:
                        ms = __import__('json').loads(ms)
                    except Exception as e:
                        logger.warning(f"Error: {e}")
                        ms = {}
                if not isinstance(ms, dict):
                    ms = {}
                if ms.get("probability_percent") is not None:
                    prob_pct = float(ms["probability_percent"])
                elif ms.get("confidence") is not None:
                    prob_pct = float(ms["confidence"])
        else:
            try:
                prob_pct = float(prob_pct)
            except (ValueError, TypeError) as e:
                logger.warning(f"Failed to parse probability_percent {prob_pct}: {e}")
                prob_pct = None

        exit_p = t.get("exit_price")
        if str(t.get("status") or "").upper() == "OPEN":
            exit_p = None
        elif exit_p is None:
            c = float(t.get("count") or 1.0) or 1.0
            e = float(t.get("entry_price") or 0.5)
            p = float(t.get("pnl") or 0.0)
            exit_p = round(max(0.0, min(1.0, (c * e + p) / c)), 4)
        elif exit_p is not None:
            try:
                exit_p = round(float(exit_p), 4)
            except (ValueError, TypeError) as e:
                logger.warning(f"Failed to parse exit_price {exit_p}: {e}")
                exit_p = None

        ml_data = t.get("ml_reasoning")
        if isinstance(ml_data, str) and ml_data.strip():
            try:
                ml_data = json.loads(ml_data)
            except Exception:
                ml_data = {}
        if not isinstance(ml_data, dict):
            ml_data = {}

        trade_sport = t.get("sport") or ml_data.get("sport") or _sport_from_ticker(ticker)
        trade_team = t.get("predicted_team") or t.get("team") or ml_data.get("predicted_team")
        if not trade_team and reason.startswith("AI Edge:"):
            import re
            m = re.search(r"AI Edge:\s*([^(]+)", reason)
            if m:
                trade_team = m.group(1).strip()
        if not trade_team and ticker.startswith("KALSHI-"):
            parts = ticker.split("-")
            if len(parts) > 2:
                trade_team = parts[2]
        if ("MVE" in ticker or "CROSSCATEGORY" in ticker) and (not trade_team or len(str(trade_team)) > 60 or str(trade_team).lower().startswith("yes ")):
            leg_st = t.get("mve_leg_stats") or {}
            n_l = leg_st.get("legs_total") or 0
            trade_team = f"{n_l}-Leg Master Combo" if n_l >= 2 else "Master Combo Parlay"

        _cid = t.get("combo_id") or ml_data.get("combo_id")
        if not _cid and isinstance(t.get("raw_json"), str):
            try:
                _rj = json.loads(t.get("raw_json"))
                _cid = _rj.get("combo_id")
            except Exception:
                pass
        elif not _cid and isinstance(t.get("raw_json"), dict):
            _cid = t.get("raw_json").get("combo_id")
        if not _cid and reason and "combo_" in reason:
            import re
            m_cid = re.search(r"combo_\w+", reason)
            if m_cid:
                _cid = m_cid.group(0)

        _lt_raw = t.get("ladder_type") or ml_data.get("ladder_type")
        _clean_lt = _lt_raw.strip().upper() if isinstance(_lt_raw, str) and not _lt_raw.startswith("ANNOTATION=") and len(_lt_raw) <= 32 else None
        _step_raw = t.get("step_number") or t.get("ladder_step") or ml_data.get("step_number")
        try:
            _step_num = int(_step_raw) if _step_raw is not None else None
        except (TypeError, ValueError):
            _step_num = None
        if _cid and str(_cid) in _cid_step_map:
            _mapped_step, _mapped_lt = _cid_step_map[str(_cid)]
            if _step_num is None:
                _step_num = _mapped_step
            if not _clean_lt and _mapped_lt:
                _clean_lt = _mapped_lt

        formatted_trades.append({
            "combo_id": _cid,
            "ladder_type": _clean_lt,
            "step_number": _step_num,
            "ladder_step": _step_num,
            "id": t.get("id"),
            "time": time_str,
            "timestamp": iso_str,
            "side": t.get("side", "").lower(),
            "strike": strike,
            "pnl_dollars": pnl,
            "status": t.get("status", "CLOSED"),
            "mode": t.get("mode", "PAPER"),
            "count": t.get("count", 0),
            "entry_price": t.get("entry_price", 0.0),
            "exit_price": exit_p,
            "reason": reason or "AUTO",
            "exit_reason": exit_reason if not (exit_reason and "REVERSAL" in str(exit_reason).upper() and (t.get("status") == "OPEN" or not t.get("exit_reason"))) else None,
            "trading_style": style if style != "REVERSAL" else current_user.get("trading_style", "AUTO"),
            "signal_source": source,
            "model_choice": t.get("model_choice", current_user.get("model_choice", "RL_DQN")),
            "probability_percent": prob_pct,
            "confidence": prob_pct,
            "is_profit_reentry": bool(t.get("is_profit_reentry") or t.get("is_second_entry") or t.get("is_third_entry") or "SECOND_ENTRY" in reason or "THIRD_ENTRY" in reason),
            "is_third_entry": bool(t.get("is_third_entry") or t.get("reentry_index") == 3 or "THIRD_ENTRY" in reason),
            "is_reversal": bool(t.get("is_reversal") or t.get("is_reverse") or "REVERSAL" in reason),
            "is_manual": bool(is_manual),
            "ticker": ticker,
            # Kalshi's result for the 15-minute market, even if this trade was sold early
            "official_result": _market_result(t),
            "market_finished": _market_finished(t.get("ticker")),
            "catalysts": t.get("catalysts", []),
            "ml_reasoning": t.get("ml_reasoning", ""),
            "market_snapshot": t.get("market_snapshot"),
            "settled_at": t.get("settled_at"),
            "market_regime": t.get("market_regime") or t.get("regime") or "",
            "direction": t.get("direction") or t.get("prediction_direction") or t.get("side", ""),
            "asset": _asset_from_ticker(ticker, t.get("asset")),
            "live_pnl": t.get("live_pnl", pnl),
            "cur_price": t.get("cur_price") or t.get("exit_bid"),
            "exit_bid": t.get("exit_bid"),
            "current_bid": t.get("current_bid") or t.get("exit_bid"),
            "current_price": t.get("current_price") or t.get("exit_bid"),
            "max_seen_bid": t.get("max_seen_bid"),
            "strike_details": t.get("strike_details"),
            "market_ticker": t.get("market_ticker"),
            "sport": trade_sport,
            "predicted_team": trade_team,
            "team": trade_team,
            "matchup": t.get("matchup") or ml_data.get("matchup") or t.get("title") or t.get("strike_details"),
            "line": t.get("line") or ml_data.get("line"),
            "mve_leg_stats": t.get("mve_leg_stats"),
            "game_time": t.get("game_time") or t.get("start_time") or ml_data.get("start_time_utc"),
            "start_time": t.get("start_time") or t.get("game_time") or ml_data.get("start_time_utc"),
            "start_label": t.get("start_label") or ml_data.get("start_label"),
            "metadata": t.get("metadata"),
            "symbol": t.get("symbol") or (ml_data.get("symbol") if isinstance(ml_data, dict) else None) or (ticker.split("_")[0] if ticker and "RH-" in str(ticker) else None),
            "vehicle": t.get("vehicle") or ("STOCK" if "RH-" in str(ticker) else None),
            "raw_json": None
        })


    ret = {
        "success": True,
        "username": current_user.get("username", "Trader"),
        "profile_pic": current_user.get("profile_pic"),
        "role": current_user.get("role", "user"),
        "user_id": current_user.get("id"),
        "api_configured": bool(current_user.get('kalshi_key_id') and current_user.get('kalshi_priv_key_encrypted')),
        "balance_dollars": balance_dollars,
        "cash_balance": balance_dollars,
        "portfolio_value": portfolio_value,
        "open_live_value": open_live_value,
        "open_paper_value": open_paper_value,
        "trading_mode": trading_mode,
        "crypto_trading_mode": c_mode,
        "sports_trading_mode": s_mode,
        "investments_trading_mode": i_mode,
        "crypto_ai_enabled": c_auto,
        "sports_ai_enabled": s_auto,
        "investments_ai_enabled": i_auto,
        "trading_universe": active_univ,
        "ai_enabled": (s_auto if "SPORTS" in active_univ else (i_auto if "INVESTMENTS" in active_univ else c_auto)),
        "trade_size_dollars": float(current_user.get("trade_size_dollars", 2.0)),
        "paper_trade_size_dollars": float(current_user.get("paper_trade_size_dollars", 2.0)),
        "compounding_enabled": bool(current_user.get("compounding_enabled", 0)),
        "compounding_current_size_live": float(current_user.get("compounding_current_size_live") or current_user.get("trade_size_dollars", 2.0)),
        "compounding_current_size_paper": float(current_user.get("compounding_current_size_paper") or current_user.get("paper_trade_size_dollars", 2.0)),
        "compounding_max_dollars": float(current_user.get("compounding_max_dollars") or 250.0),
        "target_asset": current_user.get("target_asset", "BTC"),
        "trading_style": current_user.get("trading_style", "AUTO"),
        "signal_source": current_user.get("signal_source", "RL_DQN"),
        "stop_loss_pct": float(current_user.get("stop_loss_pct", 75.0)),
        "stop_loss_enabled": bool(current_user.get("stop_loss_enabled", 1)),
        "take_profit_pct": float(current_user.get("take_profit_pct", 50.0)),
        "take_profit_enabled": bool(current_user.get("take_profit_enabled", 1)),
        "max_daily_trades": int(current_user.get("max_daily_trades", 10)),
        "max_daily_risk": float(current_user.get("max_daily_risk", 50.0)),
        "trailing_stop_enabled": bool(current_user.get("trailing_stop_enabled", 0)),
        "trailing_stop_activation_pct": float(current_user.get("trailing_stop_activation_pct", 35.0)),
        "trailing_stop_distance_pct": float(current_user.get("trailing_stop_distance_pct", 6.0)),
        "eth_exit_override": bool(current_user.get("eth_exit_override") or 0),
        "btc_model_choice": str(current_user.get("btc_model_choice") or ""),
        "eth_model_choice": str(current_user.get("eth_model_choice") or ""),
        "eth_take_profit_pct": float(current_user.get("eth_take_profit_pct") or 50.0),
        "eth_take_profit_enabled": bool(current_user.get("eth_take_profit_enabled", 1) if current_user.get("eth_take_profit_enabled") is not None else 1),
        "eth_stop_loss_pct": float(current_user.get("eth_stop_loss_pct") or 75.0),
        "eth_stop_loss_enabled": bool(current_user.get("eth_stop_loss_enabled", 1) if current_user.get("eth_stop_loss_enabled") is not None else 1),
        "eth_trailing_stop_enabled": bool(current_user.get("eth_trailing_stop_enabled") or 0),
        "eth_trailing_stop_activation_pct": float(current_user.get("eth_trailing_stop_activation_pct") or 35.0),
        "eth_trailing_stop_distance_pct": float(current_user.get("eth_trailing_stop_distance_pct") or 6.0),
        "second_entry_enabled": bool(current_user.get("second_entry_enabled", 0)),
        "second_entry_max_ask": float(current_user.get("second_entry_max_ask", 0.62)),
        "reentry_after_stop_loss": bool(current_user.get("reentry_after_stop_loss", 0)),
        "one_click_trade": bool(current_user.get("one_click_trade", 0)),
        "auto_force_trade": bool(current_user.get("auto_force_trade", 0)),
        "gemini_every_interval_enabled": bool(current_user.get("gemini_every_interval_enabled", 0)),
        "eit_enabled_assets": str(current_user.get("eit_enabled_assets") or ""), 
        "pure_ai_mode": bool(current_user.get("pure_ai_mode", 0)),
        "execute_opposite": bool(current_user.get("execute_opposite", 0)),
        "ai_dynamic_exits_enabled": bool(current_user.get("ai_dynamic_exits_enabled", 1)),
        "eit_pullback_sniper_enabled": bool(current_user.get("eit_pullback_sniper_enabled", 0)),
        "eit_sniper_max_wait_minutes": int(current_user.get("eit_sniper_max_wait_minutes", 0) or 0),
        "model_choice": current_user.get("model_choice", "RL_DQN"),
        "train_window": int(current_user.get("train_window", 4000)),
        "regularization_c": float(current_user.get("regularization_c", 0.5)),
        "class_weight": current_user.get("class_weight", "balanced"),
        "xgb_estimators": int(current_user.get("xgb_estimators", 300)),
        "xgb_max_depth": int(current_user.get("xgb_max_depth", 5)),
        "xgb_learning_rate": float(current_user.get("xgb_learning_rate", 0.1)),
        "ignore_pass_technical": bool(current_user.get("ignore_pass_technical", 0)),
        "one_shot_ai": bool(current_user.get("one_shot_ai", 0)),
        "edge_gate_enabled": bool(current_user.get("edge_gate_enabled", 1)),
        "notify_trade_results": bool(current_user.get("notify_trade_results", 1)),
        "notify_market_trends": bool(current_user.get("notify_market_trends", 1)),
        "min_edge_cents": float(current_user.get("min_edge_cents", 0.0) or 0.0),
        "use_kelly_criterion": bool(current_user.get("use_kelly_criterion", 0)),
        "atr_risk_enabled": bool(current_user.get("atr_risk_enabled", 0)),
        "min_sports_confidence": float(current_user.get("min_sports_confidence", 70.0)),
        "min_sports_edge": float(current_user.get("min_sports_edge", 3.0)),
        "sports_max_wager": float(current_user.get("sports_trade_size_dollars") or current_user.get("sports_max_wager", 10.0)),
        "sports_trade_size_dollars": float(current_user.get("sports_trade_size_dollars") or current_user.get("sports_max_wager", 10.0)),
        "sports_include_live": bool(current_user.get("sports_include_live", 0)),
        "sports_active_leagues": current_user.get("sports_active_leagues") or 'NFL,MLB,NPB/KBO,SOC,UFC,TEN,NHL',
        "sports_min_price": float(current_user.get("sports_min_price") if current_user.get("sports_min_price") is not None else 0.20),
        "sports_max_price": float(current_user.get("sports_max_price") if current_user.get("sports_max_price") is not None else 0.80),
        "sports_max_daily_trades": int(current_user.get("sports_max_daily_trades") if current_user.get("sports_max_daily_trades") is not None else 10),
        "sports_max_open_trades": int(current_user.get("sports_max_open_trades") if current_user.get("sports_max_open_trades") is not None else 5),
        "sports_max_daily_risk": float(current_user.get("sports_max_daily_risk") if current_user.get("sports_max_daily_risk") is not None else 100.0),
        "sports_tp_enabled": bool(current_user.get("sports_tp_enabled", 0)),
        "sports_tp_pct": float(current_user.get("sports_tp_pct") if current_user.get("sports_tp_pct") is not None else 35.0),
        "sports_use_kelly": bool(current_user.get("sports_use_kelly", 0)),
        "sports_market_types": current_user.get("sports_market_types") or 'GAME,SPREAD,TOTAL,PROP',
        "sports_active_props": current_user.get("sports_active_props") or 'ANYTIME_TD,PASSING_YDS,RUSHING_YDS,RECEIVING_YDS,HOME_RUNS,STRIKEOUTS,HITS_RUNS_RBIS,TOTAL_BASES,OTHER',
        "sports_sport_config": current_user.get("sports_sport_config"),
        # Investments Universe (Robinhood Stocks, ETFs & Equity Options)
        "has_robinhood_keys": bool(
            (current_user.get('rh_username_enc') and current_user.get('rh_password_enc')) or
            (current_user.get('rh_api_key_id') and current_user.get('rh_api_private_key_enc'))
        ),
        "rh_auth_mode": current_user.get("rh_auth_mode") or "ROBIN_STOCKS",
        "rh_account_type": current_user.get("rh_account_type") or "CASH",
        "investments_paper_balance": float(current_user.get("investments_paper_balance") or 10000.0),
        "investments_trade_size_dollars": float(current_user.get("investments_trade_size_dollars") or 250.0),
        "investments_paper_trade_size_dollars": float(current_user.get("investments_paper_trade_size_dollars") or 500.0),
        "investments_asset_classes": current_user.get("investments_asset_classes") or "STOCKS,ETFS,OPTIONS",
        "investments_watchlist": current_user.get("investments_watchlist") or "SPY,QQQ,NVDA,TSLA,AAPL,META,AMD,AMZN,MSFT,IWM",
        "investments_strategy": current_user.get("investments_strategy") or "ALL",
        "investments_min_confidence": float(current_user.get("investments_min_confidence") or 72.0),
        "investments_min_rvol": float(current_user.get("investments_min_rvol") or 1.3),
        "investments_max_daily_trades": int(current_user.get("investments_max_daily_trades") or 50),
        "investments_max_open_positions": int(current_user.get("investments_max_open_positions") or 5),
        "investments_max_daily_risk": float(current_user.get("investments_max_daily_risk") or 500.0),
        "investments_stock_tp_pct": float(current_user.get("investments_stock_tp_pct") or 2.5),
        "investments_stock_sl_pct": float(current_user.get("investments_stock_sl_pct") or 1.0),
        "investments_option_tp_pct": float(current_user.get("investments_option_tp_pct") or 35.0),
        "investments_option_sl_pct": float(current_user.get("investments_option_sl_pct") or 20.0),
        "investments_trailing_stop_enabled": bool(current_user.get("investments_trailing_stop_enabled") if current_user.get("investments_trailing_stop_enabled") is not None else 1),
        "investments_trailing_stop_pct": float(current_user.get("investments_trailing_stop_pct") or 0.8),
        "investments_eod_auto_flatten": bool(current_user.get("investments_eod_auto_flatten") if current_user.get("investments_eod_auto_flatten") is not None else 1),
        "investments_extended_hours": bool(current_user.get("investments_extended_hours") or 0),
        "investments_allow_fractional": bool(current_user.get("investments_allow_fractional") if current_user.get("investments_allow_fractional") is not None else 1),
        "investments_options_delta_target": float(current_user.get("investments_options_delta_target") or 0.45),
        "investments_options_dte_window": current_user.get("investments_options_dte_window") or "0DTE_WEEKLY",
        "investments_options_max_spread_pct": float(current_user.get("investments_options_max_spread_pct") or 8.0),
        "investments_options_min_oi": int(current_user.get("investments_options_min_oi") or 250),
        "investments_use_kelly": bool(current_user.get("investments_use_kelly") if current_user.get("investments_use_kelly") is not None else 1),
        "total_pnl": settled_pnl,
        "settled_pnl": settled_pnl,
        "total_pnl_pct": total_pnl_pct,
        "crypto_settled_pnl": crypto_closed_pnl,
        "sports_settled_pnl": sports_closed_pnl,
        "investments_settled_pnl": investments_closed_pnl,
        "crypto_pnl": crypto_closed_pnl,
        "sports_pnl": sports_closed_pnl,
        "investments_pnl": investments_closed_pnl,
        "universe_closed_stats": u_closed_stats,
        "live_open_pnl": round(live_open_pnl, 2),
        "win_rate": round((wins / (wins + losses)) * 100, 1) if (wins + losses) > 0 else 0.0,
        "wins": wins,
        "losses": losses,
        "recent_trades": formatted_trades
    }

    import hashlib
    data_bytes = json.dumps(ret, sort_keys=True).encode("utf-8")
    etag = hashlib.md5(data_bytes).hexdigest()
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304)
    response.headers["ETag"] = etag
    
    return ret


@router.get("/trade/{trade_id}")
def get_trade_details(trade_id: str, current_user: dict = Depends(get_current_user)):
    trade = TradeStore.get_trade_by_id(trade_id)
    if not trade:
        raise HTTPException(status_code=404, detail="Trade not found")
    # Verify user owns this trade unless admin
    if str(trade.get("user_id")) != str(current_user.get("id")) and current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Not authorized to view this trade")
    return {"success": True, "trade": trade}


@router.post("/trade/config")
def update_trade_config(req: TradingModeRequest, current_user: dict = Depends(get_current_user)):
    mode = req.mode.upper()
    if mode not in ["LIVE", "PAPER"]:
        raise HTTPException(status_code=400, detail="Invalid mode.")
        
    from backend.database.models import is_owner_account, update_user_universe_trading_mode, get_user_universe_mode, get_user_by_id
    is_owner = is_owner_account(current_user) or current_user.get("role") == "admin"
    
    target_universe = (req.universe or current_user.get("trading_universe") or "CRYPTO").upper().strip()
    
    if mode == "LIVE":
        if target_universe == "INVESTMENTS":
            u_live = get_user_by_id(current_user["id"]) or current_user
            rh_auth = bool(u_live.get("rh_mcp_token_enc") or (u_live.get("rh_username_enc") and u_live.get("rh_password_enc")) or (u_live.get("rh_api_key_id") and u_live.get("rh_api_private_key_enc")))
            if not rh_auth:
                raise HTTPException(
                    status_code=400,
                    detail="Cannot switch Investments to LIVE trading: No Robinhood credentials configured. Please link Robinhood in Investments Settings first."
                )
        else:
            has_keys = bool(current_user.get('kalshi_key_id') and current_user.get('kalshi_priv_key_encrypted'))
            if not has_keys and is_owner:
                try:
                    from backend.btc.kalshi_trader import kalshi_trader
                    if kalshi_trader and kalshi_trader.is_authenticated():
                        has_keys = True
                except Exception:
                    pass
                    
            if not has_keys:
                raise HTTPException(
                    status_code=400,
                    detail="Cannot switch to LIVE trading: No Kalshi API keys linked. Please link your Kalshi API keys in Settings first."
                )
            
    update_user_universe_trading_mode(current_user["id"], target_universe, mode)
    
    # Synchronize executor in memory
    from backend.core.registry import get_auto_executor
    from backend.routes.engine import invalidate_saas_users_cache
    invalidate_saas_users_cache(current_user["id"])
    
    if target_universe == "CRYPTO":
        if is_owner:
            get_auto_executor("BTC").set_mode(mode)
        else:
            get_auto_executor("BTC", guest_id=str(current_user["id"])).set_mode(mode)
        
    fresh_user = get_user_by_id(current_user["id"]) or current_user
    c_mode = get_user_universe_mode(fresh_user, "CRYPTO")
    s_mode = get_user_universe_mode(fresh_user, "SPORTS")
    i_mode = get_user_universe_mode(fresh_user, "INVESTMENTS")
        
    return {
        "success": True, 
        "universe": target_universe,
        "trading_mode": mode,
        "crypto_trading_mode": c_mode,
        "sports_trading_mode": s_mode,
        "investments_trading_mode": i_mode,
    }

@router.post("/trade/manual")
def manual_trade(req: ManualTradeRequest, current_user: dict = Depends(get_current_user)):
    amount = float(req.amount_dollars or 5.0)
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Trade amount must be positive.")
    side = req.direction.upper().strip()
    asset = req.asset or current_user.get("target_asset") or "BTC"
    # If target_asset is a comma-separated list like "BTC", extract the primary/first asset
    if "," in asset:
        asset = asset.split(",")[0].strip() or "BTC"
    asset = str(asset).upper().strip() or "BTC"
    mode = _resolve_crypto_mode(current_user)
    user_id = current_user["id"]

    # Auto-size manual crypto trades using the compounded stake when compounding is enabled
    if bool(current_user.get("compounding_enabled", 0)):
        _is_live_m = (mode == "LIVE")
        _base_m = max(0.50, float(current_user.get("trade_size_dollars" if _is_live_m else "paper_trade_size_dollars") or amount))
        _comp_col_m = "compounding_current_size_live" if _is_live_m else "compounding_current_size_paper"
        _comp_sz_m = float(current_user.get(_comp_col_m) or 0.0) or _base_m
        _raw_cap_m = float(current_user.get("compounding_max_dollars") or 250.0)
        _cap_m = max(_base_m, _raw_cap_m) if _is_live_m else max(_base_m * 4.0, _raw_cap_m)
        amount = round(min(_cap_m, max(0.50, _comp_sz_m)), 2)
    
    if side not in ["YES", "NO"]:
        raise HTTPException(status_code=400, detail="Direction must be YES or NO")
        
    # min_seconds_left=20 automatically rolls to the next open contract if within 20s of expiry
    market = get_kalshi_15m_market(series_ticker=f"KX{asset}15M", allow_synthetic=False, min_seconds_left=20)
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
        "asset": asset,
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
            raise HTTPException(status_code=400, detail="Cannot trade synthetic markets in LIVE mode. Switch to PAPER mode to trade GOLD.")
            
        kt = _get_user_kalshi_trader(current_user)
        
        bal_res = kt.get_balance(force_refresh=False)
        avail_bal = float(bal_res.get('balance_dollars', 0.0)) if bal_res.get('success') else 0.0
        
        # If user's available balance is lower than desired amount, adaptively size to what balance allows
        effective_budget = min(amount, avail_bal) if avail_bal > 0 else amount
        count = int(effective_budget / price)
        while count > 0 and (count * price + kalshi_order_fee(price, count)) > avail_bal:
            count -= 1
            
        if count < 1:
            raise HTTPException(status_code=400, detail=f"Insufficient Kalshi live balance (${avail_bal:.2f}) to buy 1 contract at ${price:.2f}.")

        # Place live order with is_manual=True and passed market_snapshot/available_balance to bypass extra roundtrips
        res = kt.place_order(
            ticker=market.get("ticker"),
            side="yes" if side=="YES" else "no",
            count=count,
            limit_price_dollars=price,
            dry_run=False,
            available_balance=avail_bal,
            is_manual=True,
            slippage_buffer_dollars=0.05,
            market_snapshot=market,
        )
        if not res.get("success"):
            raise HTTPException(status_code=400, detail=f"Kalshi Error: {res.get('error')}")
        trade_rec["entry_price"] = float(res.get("filled_price", price))
        trade_rec["id"] = str(res.get("client_order_id", trade_id))
        trade_rec["count"] = _filled_count(res, count)
        trade_rec["requested_count"] = count
        trade_rec["cost"] = round(trade_rec["count"] * trade_rec["entry_price"] + kalshi_order_fee(trade_rec["entry_price"], trade_rec["count"]), 2)
            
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
            available_balance=curr_bal,
            is_manual=True
        )
        if not sim.get("success"):
            raise HTTPException(status_code=400, detail=f"Paper order not filled: {sim.get('error')}")
        fill_px = float(sim.get("filled_price", price))
        fill_n = _filled_count(sim, count)
        trade_rec["entry_price"] = fill_px
        trade_rec["count"] = fill_n
        trade_rec["requested_count"] = count
        cost = fill_n * fill_px + kalshi_order_fee(fill_px, fill_n)
        trade_rec["cost"] = round(cost, 2)
        if not deduct_user_paper_balance(user_id, cost):
            raise HTTPException(status_code=400, detail=f"Insufficient paper balance. Cost: ${cost:.2f}, Bal: ${curr_bal:.2f}")
        
    # Save to SQLite under user lock
    TradeStore.insert_trade(user_id, trade_rec)
        
    with _live_balance_lock:
        _live_balance_cache.pop(user_id, None)

    return {"success": True, "trade": trade_rec}
@router.get("/open_trades_pnl")
def get_open_trades_pnl(current_user: dict = Depends(get_current_user)):
    """
    Ultra-fast (< 5ms) live PnL ticker endpoint for all active open positions (crypto and sports).
    Enables smooth 1-second mark-to-market updates in the UI with zero delay.
    """
    user_id = current_user['id']
    from backend.database.models import get_user_universe_mode
    c_mode = get_user_universe_mode(current_user, "CRYPTO")
    s_mode = get_user_universe_mode(current_user, "SPORTS")
    trading_mode = c_mode
    
    open_trades = TradeStore.get_open_trades(user_id)
    from backend.engine.live_pnl import is_sports_trade as _is_sports_t_pnl
    open_filtered = []
    for t in open_trades:
        t_mode = str(t.get("mode", "PAPER")).upper()
        if _is_sports_t_pnl(t):
            if t_mode == s_mode:
                open_filtered.append(t)
        else:
            if t_mode == c_mode:
                open_filtered.append(t)
    
    from backend.engine.live_pnl import annotate_trade_live_pnl, is_sports_trade as _is_sports_trade
    global _open_trade_pnl_cache, _open_trade_pnl_lock, _open_trade_pnl_refreshing
    if "_open_trade_pnl_cache" not in globals():
        _open_trade_pnl_cache = {}
        _open_trade_pnl_lock = threading.Lock()
        _open_trade_pnl_refreshing = set()

    annotated_trades = []
    live_open_pnl = 0.0
    now_pnl_t = time.time()

    for t in open_filtered:
        tk = str(t.get("ticker") or "").upper().strip()
        t_copy = dict(t)
        t_copy["asset"] = _asset_from_ticker(tk, t.get("asset"))
        tid = t_copy.get("id")
        # S11 fix: non-blocking stale-while-revalidate for /open_trades_pnl (prevents thread-pool stalls on slow REST)
        ann = None
        # crypto-pnl-inline: crypto quotes come from the in-memory WebSocket cache, so compute every request (no 3s cache lag).
        if tid and _is_sports_trade(t_copy):
            need_bg = False
            with _open_trade_pnl_lock:
                entry = _open_trade_pnl_cache.get(tid)
                if entry is not None:
                    c_ts, c_data = entry
                    ann = dict(t_copy)
                    ann.update(c_data)
                    if (now_pnl_t - c_ts) >= 3.0 and tid not in _open_trade_pnl_refreshing:
                        need_bg = True
                        _open_trade_pnl_refreshing.add(tid)
                elif tid not in _open_trade_pnl_refreshing:
                    need_bg = True
                    _open_trade_pnl_refreshing.add(tid)
            if need_bg:
                def _bg_open_pnl(_td=dict(t_copy), _tid=tid):
                    try:
                        res_a = annotate_trade_live_pnl(_td)
                        with _open_trade_pnl_lock:
                            _open_trade_pnl_cache[_tid] = (time.time(), res_a)
                    except Exception as _ae:
                        logger.debug(f"[OpenTradesPnl] Background refresh notice for {_tid}: {_ae}")
                    finally:
                        with _open_trade_pnl_lock:
                            _open_trade_pnl_refreshing.discard(_tid)
                threading.Thread(target=_bg_open_pnl, daemon=True, name=f"OpenPnlSync-{tid}").start()
            # On very first cold miss, compute immediately for fast WS crypto trades or return unblocked fallback
            if ann is None:
                if not _is_sports_trade(t_copy):
                    ann = annotate_trade_live_pnl(t_copy)
                    with _open_trade_pnl_lock:
                        _open_trade_pnl_cache[tid] = (time.time(), ann)
                else:
                    ann = t_copy
        else:
            ann = annotate_trade_live_pnl(t_copy)

        annotated_trades.append(ann)
        live_open_pnl += float(ann.get("live_pnl") or 0.0)
        
    return {
        "success": True,
        "open_trades": annotated_trades,
        "live_open_pnl": round(live_open_pnl, 2),
        "count": len(annotated_trades)
    }




class AIToggleRequest(BaseModel):
    enabled: bool
    universe: Optional[str] = None

@router.post("/ai_toggle")
def toggle_ai_signals(req: AIToggleRequest, current_user: dict = Depends(get_current_user)):
    from backend.database.models import update_user_universe_ai_enabled
    if req.universe:
        update_user_universe_ai_enabled(current_user["id"], req.universe, req.enabled)
    else:
        update_user_ai_enabled(current_user["id"], req.enabled)
    return {"success": True, "ai_enabled": req.enabled, "universe": req.universe}


def _close_user_crypto_trades(
    user_id: int,
    mode: str,
    current_user: dict,
    *,
    kt: Optional[KalshiTrader] = None,
    trades: Optional[list] = None,
) -> int:
    """Close all OPEN trades in `mode` ('LIVE' or 'PAPER') atomically & concurrently without double-counting."""
    from concurrent.futures import ThreadPoolExecutor

    all_open = trades if trades is not None else TradeStore.get_open_trades(user_id)
    target_trades = [
        t for t in all_open
        if t.get("status") == "OPEN" and str(t.get("mode", "PAPER")).upper() == mode
    ]
    if not target_trades and mode != "LIVE":
        return 0

    closed_count = 0
    if mode == "LIVE":
        kt = kt or _get_user_kalshi_trader(current_user)
        close_exit_prices = {}
        pos_resp = kt.get_positions()
        live_legs = []
        if pos_resp and pos_resp.get("success"):
            for p in pos_resp.get("positions", []):
                ticker = p.get("ticker")
                yes_pos = int(kt._extract_side_position(p, "YES"))
                no_pos = int(kt._extract_side_position(p, "NO"))
                if yes_pos > 0:
                    live_legs.append((ticker, "YES", yes_pos))
                if no_pos > 0:
                    live_legs.append((ticker, "NO", no_pos))

        def _close_live_leg(leg):
            tkr, s_up, qty = leg
            c_res = kt.close_position(ticker=tkr, purchased_side=s_up.lower(), count=qty, dry_run=False)
            if c_res.get("success"):
                return (tkr, s_up), float(c_res.get("exit_price", 0.5))
            err_msg = str(c_res.get("error", "")).lower()
            if "finalized" in err_msg or "not open" in err_msg or "closed" in err_msg:
                m_res = kt.get_market_result(tkr)
                if m_res.get("success") and m_res.get("result"):
                    return (tkr, s_up), (1.0 if m_res.get("result").upper() == s_up else 0.0)
            return None

        if len(live_legs) == 1:
            r = _close_live_leg(live_legs[0])
            if r:
                close_exit_prices[r[0]] = r[1]
        elif len(live_legs) > 1:
            with ThreadPoolExecutor(max_workers=min(6, len(live_legs))) as pool:
                for r in pool.map(_close_live_leg, live_legs):
                    if r:
                        close_exit_prices[r[0]] = r[1]

        matched_keys = set()
        for t in target_trades:
            entry = float(t.get("entry_price", 0.5))
            count = max(0, int(float(t.get("count", 0) or 0)))
            side = str(t.get("side", "YES")).upper()
            ticker = t.get("ticker", "")
            matched_keys.add((ticker, side))

            exit_price = close_exit_prices.get((ticker, side))
            if exit_price is None:
                c_res = kt.close_position(ticker=ticker, purchased_side=side.lower(), count=count, dry_run=False)
                if c_res.get("success"):
                    exit_price = float(c_res.get("exit_price", 0.5))
                else:
                    m_res = kt.get_market_result(ticker)
                    if m_res.get("success") and m_res.get("result"):
                        exit_price = 1.0 if m_res.get("result").upper() == side else 0.0
                    else:
                        continue

            _close = {
                "status": "CLOSED",
                "exit_reason": "MANUAL_CLOSE",
                "exit_price": round(exit_price, 4),
                "pnl": net_pnl(entry, exit_price, count),
                "settled_at": time.time(),
            }
            if TradeStore.close_if_open(user_id, t, _close):
                t.update(_close)
                closed_count += 1
        # Count any Kalshi-only positions closed that had no DB trade row
        closed_count += sum(1 for k in close_exit_prices if k not in matched_keys)
        return closed_count

    # PAPER mode: fetch market quotes concurrently for active tickers
    kt_pub = KalshiTrader(fail_fast=True)
    cached_mkt = {}
    asset_tickers = {(t.get("ticker", ""), _asset_from_ticker(t.get("ticker", ""), t.get("asset"))) for t in target_trades}
    for tkr, ast in asset_tickers:
        if tkr and tkr.startswith("KX") and "15M" in tkr:
            m = get_kalshi_15m_market(series_ticker=f"KX{ast}15M")
            if m and m.get("status") == "active" and m.get("ticker") == tkr:
                cached_mkt[tkr] = m

    def _resolve_paper_exit(t):
        entry = float(t.get("entry_price", 0.5))
        count = max(0, int(float(t.get("count", 0) or 0)))
        side = str(t.get("side", "YES")).upper()
        ticker = t.get("ticker", "")
        raw_exit = None
        m = cached_mkt.get(ticker)
        if m:
            raw_exit = m.get("yes_bid") if side == "YES" else m.get("no_bid")
        else:
            quote_data = kt_pub.get_market_quote(ticker)
            if quote_data.get("success"):
                raw_exit = quote_data.get("yes_bid") if side == "YES" else quote_data.get("no_bid")
            else:
                m_res = kt_pub.get_market_result(ticker)
                if m_res.get("success") and m_res.get("result"):
                    raw_exit = 1.0 if m_res.get("result").upper() == side else 0.0

        if raw_exit is None or float(raw_exit) < 0:
            exit_price = entry
        else:
            exit_price = float(raw_exit)
            if 0.0 < exit_price < 1.0 and ticker not in cached_mkt:
                try:
                    from backend.btc.kalshi_trader import paper_exit_price
                    exit_price = paper_exit_price(ticker, side.lower(), count, exit_price) or exit_price
                except Exception as e:
                    logger.debug(f"paper book close-all fallback: {e}")
        return t, entry, count, exit_price

    if len(target_trades) == 1:
        resolved = [_resolve_paper_exit(target_trades[0])]
    else:
        with ThreadPoolExecutor(max_workers=min(6, len(target_trades))) as pool:
            resolved = list(pool.map(_resolve_paper_exit, target_trades))

    total_credit = 0.0
    for t, entry, count, exit_price in resolved:
        _close = {
            "exit_reason": "MANUAL_CLOSE",
            "exit_price": round(exit_price, 4),
            "pnl": net_pnl(entry, exit_price, count),
            "settled_at": time.time(),
        }
        if not TradeStore.close_if_open(user_id, t, _close):
            continue
        total_credit += count * exit_price - kalshi_order_fee(exit_price, count)
        t.update(_close)
        t["status"] = "CLOSED"
        closed_count += 1

    if total_credit > 0:
        credit_user_paper_balance(user_id, total_credit)
    return closed_count


@router.post("/trade/close_all")
def close_all_trades(current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    mode = _resolve_crypto_mode(current_user)
    closed_count = _close_user_crypto_trades(user_id, mode, current_user)
    with _live_balance_lock:
        _live_balance_cache.pop(user_id, None)
    return {"success": True, "closed_count": closed_count}

@router.post("/trade/close/{trade_id}")
def close_individual_trade(
    trade_id: str, 
    action: Optional[str] = Query(None),
    payload: Optional[CloseTradeRequest] = None,
    current_user: dict = Depends(get_current_user)
):
    if payload and hasattr(payload, 'action') and payload.action:
        action = payload.action

    user_id = current_user['id']
    trades = TradeStore.get_open_trades(user_id)
    target_trade = next((t for t in trades if str(t.get('id')) == str(trade_id) and str(t.get('status', '')).upper() == 'OPEN'), None)
    if not target_trade:
        raise HTTPException(status_code=404, detail="Open trade not found.")
    # Close according to how the trade was opened, not the account's current mode
    mode = str(target_trade.get('mode') or current_user.get('trading_mode', 'PAPER')).upper()

    ticker = target_trade.get('ticker')
    side = str(target_trade.get('side', '')).lower()
    count = int(target_trade.get('count', 0))
    entry = float(target_trade.get("entry_price", 0.5))

    exit_price = entry  # Fallback

    if mode == 'LIVE':
        kt = _get_user_kalshi_trader(current_user)
        if not kt.is_authenticated(): raise HTTPException(status_code=400, detail="Failed to auth with Kalshi.")
        
        if count > 0:
            _est_bid = None
            try:
                _series = str(ticker or "").split("-")[0] or "KXBTC15M"
                _m = get_kalshi_15m_market(series_ticker=_series)
                if _m and _m.get("status") == "active" and _m.get("ticker") == ticker:
                    _raw_b = _m.get("yes_bid") if side.upper() == "YES" else _m.get("no_bid")
                    if _raw_b is not None and 0.0 < float(_raw_b) < 1.0:
                        _est_bid = float(_raw_b)
            except Exception:
                _est_bid = None
            close_res = kt.close_position(
                ticker=ticker,
                purchased_side=side,
                count=count,
                dry_run=False,
                estimated_exit_price=_est_bid,
                slippage_cushion=0.03,
                fast_manual=True,
            )
            if close_res.get("success"):
                exit_price = float(close_res.get("exit_price", entry))
            else:
                err_msg = str(close_res.get("error", "")).lower()
                if "finalized" in err_msg or "not open" in err_msg or "closed" in err_msg:
                    m_res = kt.get_market_result(ticker)
                    if m_res.get("success") and m_res.get("result"):
                        win = (m_res.get("result").upper() == side.upper())
                        exit_price = 1.0 if win else 0.0
                    else:
                        raise HTTPException(status_code=400, detail="Market already finalizing/closed. Trade will settle shortly.")
                else:
                    raise HTTPException(status_code=400, detail=close_res.get("error", "Live close failed."))
        
    else:
        # Use the asset-correct cached 15m market (kept warm by the background poller + WS overlay)
        # so manual PAPER closes settle in < 2ms without blocking on REST /orderbook.
        try:
            _series = str(ticker or "").split("-")[0] or "KXBTC15M"
            market = get_kalshi_15m_market(series_ticker=_series)
        except Exception:
            market = None
        raw_exit = None
        _used_ws_cache = False
        if market and market.get("status") == "active" and market.get("ticker") == ticker:
            raw_exit = market.get("yes_bid") if side.upper() == "YES" else market.get("no_bid")
            _used_ws_cache = True
        else:
            kt_pub = KalshiTrader(fail_fast=True)
            quote_data = kt_pub.get_market_quote(ticker)
            if quote_data.get("success"):
                raw_exit = quote_data.get("yes_bid") if side.upper() == "YES" else quote_data.get("no_bid")
            else:
                m_res = kt_pub.get_market_result(ticker)
                if m_res.get("success") and m_res.get("result"):
                    win = (m_res.get("result").upper() == side.upper())
                    raw_exit = 1.0 if win else 0.0

        if raw_exit is None or float(raw_exit) < 0:
            raise HTTPException(status_code=400, detail="Cannot close: No bids available on orderbook.")
        else:
            exit_price = float(raw_exit)
        if 0.0 < exit_price < 1.0 and not _used_ws_cache:  # only walk REST book when WS cache wasn't available
            try:
                from backend.btc.kalshi_trader import paper_exit_price
                exit_price = paper_exit_price(ticker, side.lower(), count, exit_price) or exit_price
            except Exception as e:
                logger.debug(f"paper book close fallback: {e}")

    req_action_upper = str(action or "MANUAL_CLOSE").upper()
    if req_action_upper == "CLOSE":
        req_action_upper = "MANUAL_CLOSE"
    is_take_profit = ("PROFIT" in req_action_upper)
    resolved_exit_reason = "TAKE_PROFIT" if is_take_profit else req_action_upper


    target_trade["status"] = "CLOSED"
    target_trade["exit_reason"] = resolved_exit_reason
    if is_take_profit:
        target_trade["is_manual"] = False  # preserve AI bot trade classification
    target_trade["exit_price"] = round(exit_price, 4)
    target_trade["pnl"] = net_pnl(entry, exit_price, count)
    target_trade["settled_at"] = time.time()
        
    claimed = TradeStore.close_if_open(user_id, target_trade, {
        "exit_reason": resolved_exit_reason,
        "exit_price": target_trade["exit_price"],
        "pnl": target_trade["pnl"],
        "settled_at": target_trade.get("settled_at")
    })
    if mode != 'LIVE':
        if not claimed:
            raise HTTPException(status_code=409, detail="Trade was already closed.")
        # Credit exactly once — only the caller that actually closed the trade
        credit_user_paper_balance(user_id, count * exit_price - kalshi_order_fee(exit_price, count))

    _comp_res_close = None
    if claimed:
        try:
            from backend.database.models import apply_crypto_compounding_result
            _fresh_u_close = get_user_by_id(user_id) or current_user
            _comp_res_close = apply_crypto_compounding_result(
                user=_fresh_u_close,
                mode=mode,
                ticker=ticker,
                pnl=float(target_trade.get("pnl") or 0.0),
                asset=str(target_trade.get("asset") or ""),
            )
            if _comp_res_close:
                _c_pnl = float(target_trade.get("pnl") or 0.0)
                _c_sign = "+" if _c_pnl >= 0 else "-"
                _c_skim = f", skim ${_comp_res_close['skim_dollars']:.2f} (25%)" if _comp_res_close["skim_dollars"] > 0 else ""
                logger.info(
                    f"[Compounding] User {_fresh_u_close.get('username', user_id)} ({mode}) "
                    f"{_comp_res_close['asset']} {resolved_exit_reason} ({_c_sign}${abs(_c_pnl):.2f}{_c_skim}) -> next stake ${_comp_res_close['next_size']:.2f}"
                )
        except Exception as _ce_comp:
            logger.warning(f"[Compounding] Manual close compounding update warning for user {user_id}: {_ce_comp}")

    with _live_balance_lock:
        _live_balance_cache.pop(user_id, None)

    _live_kt_for_reentry = kt if (mode == 'LIVE' and 'kt' in locals()) else None

    def _post_close_tasks(kt=_live_kt_for_reentry):
        reentry_trade = None
        if is_take_profit:
            # 1. Release order_intents for this user on this ticker so automated orders are not blocked
            try:
                from backend.database import order_intents
                acc_key = order_intents.account_key_for_user(user_id)
                order_intents.release(acc_key, ticker)
                order_intents.release(acc_key, f"{ticker}#second_entry")
                order_intents.release(acc_key, f"{ticker}#third_entry")
            except Exception as _oe:
                logger.warning(f"[Routes] Failed to release order_intents for user {user_id}: {_oe}")

            # 2. Release in-memory interval lockout cache for this user
            try:
                from backend.btc.auto_executor.shared import _user_last_traded_cache, _user_last_traded_lock
                with _user_last_traded_lock:
                    for k in [k for k in _user_last_traded_cache if k[0] == user_id]:
                        _user_last_traded_cache.pop(k, None)
            except Exception as _ce:
                logger.warning(f"[Routes] Failed to release _user_last_traded_cache for user {user_id}: {_ce}")

            # 3. Clear single-tenant auto-executor lockout if running
            try:
                from backend.core.registry import get_auto_executor
                ex = get_auto_executor()
                if ex:
                    ex.last_traded_interval = None
            except Exception:
                pass

            # 4. Immediately evaluate tactical pullback re-entry (2nd / 3rd entry DCA)
            try:
                from backend.saas_settler import trigger_saas_take_profit_reentry
                reentry_trade = trigger_saas_take_profit_reentry(
                    user_id=user_id,
                    closed_trade=target_trade,
                    exit_price=exit_price,
                    is_user_initiated=True,
                    live_kt=kt
                )
            except Exception as _re:
                logger.error(f"[Routes] Error triggering take profit re-entry for user {user_id}: {_re}", exc_info=True)

        # Sync to user's trades_history.json file on disk if it exists
        try:
            from backend.database.models import DATA_DIR
            hist_path = os.path.join(DATA_DIR, 'users', str(user_id), 'trades_history.json')
            if os.path.exists(hist_path):
                from backend.btc.io_utils import atomic_json_write
                with open(hist_path, 'r', encoding='utf-8') as f:
                    disk_trades = json.load(f)
                found = False
                for dt in disk_trades:
                    if dt.get('id') == trade_id:
                        dt['status'] = 'CLOSED'
                        dt['exit_reason'] = resolved_exit_reason
                        dt['exit_price'] = target_trade['exit_price']
                        dt['pnl'] = target_trade['pnl']
                        dt['settled_at'] = target_trade['settled_at']
                        if is_take_profit:
                            dt['is_manual'] = False
                        found = True
                        break
                if found:
                    atomic_json_write(hist_path, disk_trades, indent=4)
        except Exception as _he:
            logger.warning(f"[Routes] Could not update disk trades_history.json: {_he}")

    # Respond immediately; re-entry evaluation and history sync run in the background.
    import threading as _pc_threading
    _pc_threading.Thread(target=_post_close_tasks, daemon=True, name=f"PostClose-{trade_id}").start()

    return {
        "success": True,
        "trade_id": trade_id,
        "exit_price": exit_price,
        "pnl": target_trade["pnl"],
        "exit_reason": resolved_exit_reason,
        "compounding_next_stake": _comp_res_close["next_size"] if _comp_res_close else None,
        "compounding_skim_dollars": _comp_res_close["skim_dollars"] if _comp_res_close else 0.0,
        "reentry_triggered": False,
        "reentry_pending": bool(is_take_profit),
        "reentry_trade": None
    }


@router.post("/trade/take_profit/{trade_id}")
def take_profit_individual_trade(trade_id: str, current_user: dict = Depends(get_current_user)):
    return close_individual_trade(trade_id=trade_id, action="TAKE_PROFIT", payload=None, current_user=current_user)


@router.post("/user/config")
def set_user_config(req: UserConfigRequest, current_user: dict = Depends(get_current_user)):
    sports_wager_val = req.sports_trade_size_dollars if req.sports_trade_size_dollars is not None else (
        req.sports_trade_size if req.sports_trade_size is not None else (
            req.sports_max_wager if req.sports_max_wager is not None else float(
                current_user.get("sports_trade_size_dollars") or current_user.get("sports_max_wager", 10.0)
            )
        )
    )

    if req.crypto_ai_enabled is not None:
        try:
            from backend.database.models import update_user_universe_ai_enabled
            update_user_universe_ai_enabled(current_user["id"], "CRYPTO", req.crypto_ai_enabled)
        except Exception as e:
            logger.warning(f"Failed to update crypto_ai_enabled in set_user_config: {e}")

    if req.sports_ai_enabled is not None:
        try:
            from backend.database.models import update_user_universe_ai_enabled
            update_user_universe_ai_enabled(current_user["id"], "SPORTS", req.sports_ai_enabled)
        except Exception as e:
            logger.warning(f"Failed to update sports_ai_enabled in set_user_config: {e}")

    if req.investments_ai_enabled is not None:
        try:
            from backend.database.models import update_user_universe_ai_enabled
            update_user_universe_ai_enabled(current_user["id"], "INVESTMENTS", req.investments_ai_enabled)
        except Exception as e:
            logger.warning(f"Failed to update investments_ai_enabled in set_user_config: {e}")

    if req.ai_enabled is not None:
        try:
            update_user_ai_enabled(current_user["id"], req.ai_enabled)
        except Exception as e:
            logger.warning(f"Failed to update ai_enabled in set_user_config: {e}")

    if req.trading_universe is not None:
        try:
            from backend.database.models import update_user_trading_universe
            update_user_trading_universe(current_user["id"], req.trading_universe)
        except Exception as e:
            logger.warning(f"Failed to update trading_universe in set_user_config: {e}")

    try:
        from backend.database.models import update_user_compounding_config
        _old_live_sz = float(current_user.get("trade_size_dollars", 2.0) or 2.0)
        _old_paper_sz = float(current_user.get("paper_trade_size_dollars", 2.0) or 2.0)
        _new_live_sz = float(req.trade_size_dollars) if req.trade_size_dollars is not None else _old_live_sz
        _new_paper_sz = float(req.paper_trade_size_dollars) if req.paper_trade_size_dollars is not None else _old_paper_sz
        _was_comp = bool(current_user.get("compounding_enabled", 0))
        _reset_live = None
        _reset_paper = None
        if req.compounding_reset or (req.compounding_enabled is True and not _was_comp):
            _reset_live = _new_live_sz
            _reset_paper = _new_paper_sz
        else:
            if req.trade_size_dollars is not None and abs(_new_live_sz - _old_live_sz) > 1e-6:
                _reset_live = _new_live_sz
            if req.paper_trade_size_dollars is not None and abs(_new_paper_sz - _old_paper_sz) > 1e-6:
                _reset_paper = _new_paper_sz
        if (
            req.compounding_enabled is not None
            or req.compounding_max_dollars is not None
            or _reset_live is not None
            or _reset_paper is not None
        ):
            update_user_compounding_config(
                current_user["id"],
                enabled=req.compounding_enabled,
                max_dollars=req.compounding_max_dollars,
                reset_live_size=_reset_live,
                reset_paper_size=_reset_paper,
            )
    except Exception as e:
        logger.warning(f"Failed to update compounding config in set_user_config: {e}")

    update_user_config(
        current_user["id"], 
        req.trade_size_dollars if req.trade_size_dollars is not None else float(current_user.get("trade_size_dollars", 2.0)),
        req.paper_trade_size_dollars if req.paper_trade_size_dollars is not None else float(current_user.get("paper_trade_size_dollars", 2.0)),
        req.stop_loss_pct if req.stop_loss_pct is not None else float(current_user.get("stop_loss_pct", 75.0)),
        req.stop_loss_enabled if req.stop_loss_enabled is not None else bool(current_user.get("stop_loss_enabled", 1)),
        req.one_click_trade if req.one_click_trade is not None else bool(current_user.get("one_click_trade", 0)),
        req.auto_force_trade if req.auto_force_trade is not None else bool(current_user.get("auto_force_trade", 0)),
        req.target_asset if req.target_asset is not None else current_user.get("target_asset", "BTC"),
        req.trading_style if req.trading_style is not None else current_user.get("trading_style", "AUTO"),
        req.signal_source if req.signal_source is not None else current_user.get("signal_source", "RL_DQN"),
        req.take_profit_pct if req.take_profit_pct is not None else float(current_user.get("take_profit_pct", 50.0)),
        req.take_profit_enabled if req.take_profit_enabled is not None else bool(current_user.get("take_profit_enabled", 1)),
        req.max_daily_trades if req.max_daily_trades is not None else int(current_user.get("max_daily_trades", 10)),
        req.max_daily_risk if req.max_daily_risk is not None else float(current_user.get("max_daily_risk", 50.0)),
        req.trailing_stop_enabled if req.trailing_stop_enabled is not None else bool(current_user.get("trailing_stop_enabled", 0)),
        req.trailing_stop_activation_pct if req.trailing_stop_activation_pct is not None else float(current_user.get("trailing_stop_activation_pct", 35.0)),
        req.trailing_stop_distance_pct if req.trailing_stop_distance_pct is not None else float(current_user.get("trailing_stop_distance_pct", 6.0)),
        req.second_entry_enabled if req.second_entry_enabled is not None else bool(current_user.get("second_entry_enabled", 0)),
        req.second_entry_max_ask if req.second_entry_max_ask is not None else float(current_user.get("second_entry_max_ask", 0.62)),
        req.reentry_after_stop_loss if req.reentry_after_stop_loss is not None else bool(current_user.get("reentry_after_stop_loss", 0)),
        req.model_choice if req.model_choice is not None else current_user.get("model_choice", "RL_DQN"),
        req.train_window if req.train_window is not None else int(current_user.get("train_window", 4000)),
        req.regularization_c if req.regularization_c is not None else float(current_user.get("regularization_c", 0.5)),
        req.class_weight if req.class_weight is not None else current_user.get("class_weight", "balanced"),
        req.xgb_estimators if req.xgb_estimators is not None else int(current_user.get("xgb_estimators", 300)),
        req.xgb_max_depth if req.xgb_max_depth is not None else int(current_user.get("xgb_max_depth", 5)),
        req.xgb_learning_rate if req.xgb_learning_rate is not None else float(current_user.get("xgb_learning_rate", 0.1)),
        req.ignore_pass_technical if req.ignore_pass_technical is not None else bool(current_user.get("ignore_pass_technical", 0)),
        req.one_shot_ai if req.one_shot_ai is not None else bool(current_user.get("one_shot_ai", 0)),
        req.notify_trade_results if req.notify_trade_results is not None else bool(current_user.get("notify_trade_results", 1)),
        req.notify_market_trends if req.notify_market_trends is not None else bool(current_user.get("notify_market_trends", 1)),
        req.use_kelly_criterion if req.use_kelly_criterion is not None else bool(current_user.get("use_kelly_criterion", 0)),
        req.trading_universe if req.trading_universe is not None else current_user.get("trading_universe", "CRYPTO"),
        req.min_sports_confidence if req.min_sports_confidence is not None else float(current_user.get("min_sports_confidence", 70.0)),
        req.min_sports_edge if req.min_sports_edge is not None else float(current_user.get("min_sports_edge", 3.0)),
        sports_wager_val,
        req.sports_include_live if req.sports_include_live is not None else bool(current_user.get("sports_include_live", 0)),
        sports_wager_val,
        sports_active_leagues=req.sports_active_leagues,
        sports_min_price=req.sports_min_price,
        sports_max_price=req.sports_max_price,
        sports_max_daily_trades=req.sports_max_daily_trades,
        sports_max_open_trades=req.sports_max_open_trades,
        sports_max_daily_risk=req.sports_max_daily_risk,
        sports_tp_enabled=req.sports_tp_enabled,
        sports_tp_pct=req.sports_tp_pct,
        sports_use_kelly=req.sports_use_kelly,
        sports_market_types=req.sports_market_types,
        sports_active_props=req.sports_active_props,
        sports_sport_config=req.sports_sport_config,
        sports_strategy=req.sports_strategy,
        sports_max_parlay_legs=req.sports_max_parlay_legs
    )

    # Investments Universe config updates
    investments_updates = {}
    inv_fields = [
        "investments_trade_size_dollars", "investments_paper_trade_size_dollars",
        "investments_asset_classes", "investments_watchlist", "investments_strategy",
        "investments_min_confidence", "investments_min_rvol",
        "investments_max_daily_trades", "investments_max_open_positions", "investments_max_daily_risk",
        "investments_stock_tp_pct", "investments_stock_sl_pct",
        "investments_option_tp_pct", "investments_option_sl_pct",
        "investments_trailing_stop_enabled", "investments_trailing_stop_pct",
        "investments_eod_auto_flatten", "investments_extended_hours", "investments_allow_fractional",
        "investments_options_delta_target", "investments_options_dte_window",
        "investments_options_max_spread_pct", "investments_options_min_oi", "investments_use_kelly",
        "rh_auth_mode", "rh_account_type"
    ]
    for fld in inv_fields:
        val = getattr(req, fld, None)
        if val is not None:
            investments_updates[fld] = val
    if investments_updates:
        try:
            from backend.database.models import update_user_investments_config
            update_user_investments_config(current_user["id"], investments_updates)
        except Exception as e:
            logger.warning(f"Failed to update user investments config: {e}")

    if req.edge_gate_enabled is not None or req.min_edge_cents is not None:
        update_user_edge_gate(current_user["id"], req.edge_gate_enabled, req.min_edge_cents)

    if req.atr_risk_enabled is not None:
        from backend.database.models import update_user_atr_risk
        update_user_atr_risk(current_user["id"], req.atr_risk_enabled)

    if req.gemini_every_interval_enabled is not None:
        from backend.database.models import update_user_gemini_every_interval
        update_user_gemini_every_interval(current_user["id"], req.gemini_every_interval_enabled)

    if req.eit_enabled_assets is not None:
        from backend.database.models import update_user_eit_enabled_assets
        update_user_eit_enabled_assets(current_user["id"], req.eit_enabled_assets)

    if req.pure_ai_mode is not None:
        from backend.database.models import update_user_pure_ai_mode
        update_user_pure_ai_mode(current_user["id"], req.pure_ai_mode)

    if req.execute_opposite is not None:
        from backend.database.models import update_user_execute_opposite
        update_user_execute_opposite(current_user["id"], req.execute_opposite)

    if req.ai_dynamic_exits_enabled is not None:
        from backend.database.models import get_db_connection
        conn = get_db_connection()
        try:
            conn.execute("UPDATE users SET ai_dynamic_exits_enabled = ? WHERE id = ?", (1 if req.ai_dynamic_exits_enabled else 0, int(current_user["id"])))
            conn.commit()
        finally:
            conn.close()

    if req.eit_pullback_sniper_enabled is not None or req.eit_sniper_max_wait_minutes is not None:
        from backend.database.models import update_user_eit_pullback_sniper
        update_user_eit_pullback_sniper(current_user["id"], enabled=req.eit_pullback_sniper_enabled, max_wait_minutes=req.eit_sniper_max_wait_minutes)

    if req.regime_mode is not None:
        from backend.database.models import get_db_connection
        conn = get_db_connection()
        try:
            conn.execute("UPDATE users SET regime_mode = ? WHERE id = ?", (str(req.regime_mode).strip().upper(), int(current_user["id"])))
            conn.commit()
        finally:
            conn.close()

    if req.chop_engine_enabled is not None:
        from backend.database.models import get_db_connection
        conn = get_db_connection()
        try:
            conn.execute("UPDATE users SET chop_engine_enabled = ? WHERE id = ?", (1 if req.chop_engine_enabled else 0, int(current_user["id"])))
            conn.commit()
        finally:
            conn.close()

    # per-asset model selection ("" = use the account-wide model)
    _amc_up = {k: getattr(req, k) for k in ("btc_model_choice", "eth_model_choice") if getattr(req, k, None) is not None}
    _allowed_models = {"", "shadow-ai", "gemini-3.5-flash-lite", "gemini-decision-2"}
    _amc_up = {k: v for k, v in _amc_up.items() if str(v).strip() in _allowed_models}
    if _amc_up:
        from backend.database.models import get_db_connection
        conn = get_db_connection()
        try:
            conn.execute("UPDATE users SET " + ", ".join(f"{k} = ?" for k in _amc_up) + " WHERE id = ?", [str(v).strip() for v in _amc_up.values()] + [int(current_user["id"])])
            conn.commit()
        finally:
            conn.close()

    # eth-exit-settings: per-asset ETH exit overrides (BTC keeps the global fields)
    _eth_up = {k: getattr(req, k) for k in ("eth_exit_override","eth_take_profit_pct","eth_take_profit_enabled","eth_stop_loss_pct","eth_stop_loss_enabled","eth_trailing_stop_enabled","eth_trailing_stop_activation_pct","eth_trailing_stop_distance_pct") if getattr(req, k, None) is not None}
    if _eth_up:
        from backend.database.models import get_db_connection
        conn = get_db_connection()
        try:
            _vals = [(1 if isinstance(v, bool) and v else (0 if isinstance(v, bool) else float(v))) for v in _eth_up.values()]
            conn.execute("UPDATE users SET " + ", ".join(f"{k} = ?" for k in _eth_up) + " WHERE id = ?", _vals + [int(current_user["id"])])
            conn.commit()
        finally:
            conn.close()

    if req.chop_take_profit_cents is not None:
        from backend.database.models import get_db_connection
        conn = get_db_connection()
        try:
            conn.execute("UPDATE users SET chop_take_profit_cents = ? WHERE id = ?", (float(req.chop_take_profit_cents), int(current_user["id"])))
            conn.commit()
        finally:
            conn.close()
    
    if req.trading_mode:
        m = req.trading_mode.strip().upper()
        if m in ["LIVE", "PAPER"]:
            if m == "LIVE":
                if not current_user.get('kalshi_key_id') or not current_user.get('kalshi_priv_key_encrypted'):
                    raise HTTPException(
                        status_code=400,
                        detail="Cannot switch to LIVE trading: No Kalshi API keys linked. Please link your Kalshi API keys in Settings first."
                    )
            update_user_trading_mode(current_user["id"], m)
    
    u_fresh = get_user_by_id(current_user["id"]) or current_user

    # Immediately apply to current live engine memory
    ex = get_auto_executor("BTC", guest_id=current_user["id"])
    new_settings = ex.ai_settings.copy() if hasattr(ex, 'ai_settings') else {}
    new_settings["trade_size_dollars"] = float(u_fresh.get("trade_size_dollars", 2.0))
    new_settings["paper_trade_size_dollars"] = float(u_fresh.get("paper_trade_size_dollars", 2.0))
    new_settings["stop_loss_pct"] = float(u_fresh.get("stop_loss_pct", 75.0))
    new_settings["stopLossPercent"] = float(u_fresh.get("stop_loss_pct", 75.0))
    new_settings["stop_loss_enabled"] = bool(u_fresh.get("stop_loss_enabled", 1))
    new_settings["stopLossEnabled"] = bool(u_fresh.get("stop_loss_enabled", 1))
    new_settings["one_click_trade"] = bool(u_fresh.get("one_click_trade", 0))
    new_settings["auto_force_trade"] = bool(u_fresh.get("auto_force_trade", 0))
    new_settings["gemini_every_interval_enabled"] = bool(u_fresh.get("gemini_every_interval_enabled", 0))
    new_settings["eit_enabled_assets"] = str(u_fresh.get("eit_enabled_assets") or "")
    new_settings["pure_ai_mode"] = bool(u_fresh.get("pure_ai_mode", 0))
    new_settings["execute_opposite"] = bool(u_fresh.get("execute_opposite", 0))
    new_settings["ai_dynamic_exits_enabled"] = bool(u_fresh.get("ai_dynamic_exits_enabled", 1))
    new_settings["eit_pullback_sniper_enabled"] = bool(u_fresh.get("eit_pullback_sniper_enabled", 0))
    new_settings["eit_sniper_max_wait_minutes"] = int(u_fresh.get("eit_sniper_max_wait_minutes", 0) or 0)
    new_settings["regime_mode"] = u_fresh.get("regime_mode", "AUTO_ADAPTIVE")
    new_settings["chop_engine_enabled"] = bool(u_fresh.get("chop_engine_enabled", 1))
    new_settings["chop_take_profit_cents"] = float(u_fresh.get("chop_take_profit_cents", 12.0) or 12.0)
    new_settings["target_asset"] = u_fresh.get("target_asset", "BTC")
    new_settings["trading_style"] = u_fresh.get("trading_style", "AUTO")
    new_settings["signal_source"] = u_fresh.get("signal_source", "RL_DQN")
    new_settings["take_profit_pct"] = float(u_fresh.get("take_profit_pct", 50.0))
    new_settings["takeProfitPercent"] = float(u_fresh.get("take_profit_pct", 50.0))
    new_settings["take_profit_enabled"] = bool(u_fresh.get("take_profit_enabled", 1))
    new_settings["takeProfitEnabled"] = bool(u_fresh.get("take_profit_enabled", 1))
    new_settings["max_daily_trades"] = int(u_fresh.get("max_daily_trades", 10))
    new_settings["max_daily_risk"] = float(u_fresh.get("max_daily_risk", 50.0))
    new_settings["trailing_stop_enabled"] = bool(u_fresh.get("trailing_stop_enabled", 0))
    new_settings["trailingStopEnabled"] = bool(u_fresh.get("trailing_stop_enabled", 0))
    new_settings["trailing_stop_activation_pct"] = float(u_fresh.get("trailing_stop_activation_pct", 35.0))
    new_settings["trailing_stop_distance_pct"] = float(u_fresh.get("trailing_stop_distance_pct", 6.0))
    new_settings["second_entry_enabled"] = bool(u_fresh.get("second_entry_enabled", 0))
    new_settings["secondEntryEnabled"] = bool(u_fresh.get("second_entry_enabled", 0))
    new_settings["second_entry_max_ask"] = float(u_fresh.get("second_entry_max_ask", 0.62))
    new_settings["reentry_after_stop_loss"] = bool(u_fresh.get("reentry_after_stop_loss", 0))
    new_settings["reentryAfterStopLoss"] = bool(u_fresh.get("reentry_after_stop_loss", 0))
    
    new_settings["model_choice"] = u_fresh.get("model_choice", "RL_DQN")
    new_settings["train_window"] = int(u_fresh.get("train_window", 4000))
    new_settings["regularization_c"] = float(u_fresh.get("regularization_c", 0.5))
    new_settings["class_weight"] = u_fresh.get("class_weight", "balanced")
    new_settings["xgb_estimators"] = int(u_fresh.get("xgb_estimators", 300))
    new_settings["xgb_max_depth"] = int(u_fresh.get("xgb_max_depth", 5))
    new_settings["xgb_learning_rate"] = float(u_fresh.get("xgb_learning_rate", 0.1))
    new_settings["ignore_pass_technical"] = bool(u_fresh.get("ignore_pass_technical", 0))
    new_settings["one_shot_ai"] = bool(u_fresh.get("one_shot_ai", 0))
    new_settings["use_kelly_criterion"] = bool(u_fresh.get("use_kelly_criterion", 0))
    new_settings["useKellyCriterion"] = bool(u_fresh.get("use_kelly_criterion", 0))
    new_settings["atr_risk_enabled"] = bool(u_fresh.get("atr_risk_enabled", 0))
    new_settings["edge_gate_enabled"] = bool(u_fresh.get("edge_gate_enabled", 0))
    new_settings["min_edge_cents"] = float(u_fresh.get("min_edge_cents", 0.0) or 0.0)

    ex.set_ai_settings(new_settings)
    
    # Set the execution bounds directly on the executor instance
    ex.set_risk_limits(
        max_daily_risk=float(u_fresh.get("max_daily_risk", 50.0)),
        max_daily_trades=int(u_fresh.get("max_daily_trades", 10))
    )
    
    return {"success": True}

@router.post("/trade/force_ml")
def force_ml_trade(
    req: Optional[ForceMLTradeRequest] = Body(default=None),
    current_user: dict = Depends(get_current_user),
):
    from concurrent.futures import ThreadPoolExecutor

    asset = (req.asset if req and req.asset else None) or current_user.get("target_asset") or "BTC"
    if "," in asset:
        asset = asset.split(",")[0].strip() or "BTC"
    asset = str(asset).upper().strip() or "BTC"

    # 1 & 2. Fetch ML Analysis and active 15m market concurrently
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_analysis = pool.submit(get_cached_btc_analysis, asset=asset, timeframe="15m")
        f_market = pool.submit(get_kalshi_15m_market, series_ticker=f"KX{asset}15M", min_seconds_left=45)
        try:
            _, analysis = f_analysis.result()
        except (json.JSONDecodeError, FileNotFoundError, OSError, ValueError, KeyError) as e:
            logger.error(f"Failed to fetch ML analysis for {asset}: {e}")
            raise HTTPException(status_code=500, detail="Failed to fetch ML analysis")
        market = f_market.result()

    signals_path = os.path.join(os.path.dirname(__file__), "..", "data", "signals.json")
    active_sig = {}
    if os.path.exists(signals_path):
        try:
            with open(signals_path, "r", encoding="utf-8") as sf:
                all_sigs = json.load(sf)
                active_sig = all_sigs.get(asset, {})
        except Exception:
            pass

    sig_dir = str(active_sig.get("recommended_direction", "")).upper().strip()
    if sig_dir in ["YES", "NO"]:
        direction = sig_dir
    elif sig_dir == "PASS":
        reason = active_sig.get("reason", "Safety veto active")
        raise HTTPException(
            status_code=400,
            detail=f"Force AI blocked: Shadow AI is standing down on {asset} ({reason}). Forcing entry violates active risk vetoes."
        )
    else:
        forecast = analysis.get("target_benchmark", {}).get("next_contract_forecast", {})
        forecast_dir = str(forecast.get("direction", "")).upper().strip()
        
        if forecast_dir in ["ABOVE", "UP", "YES"]:
            direction = "YES"
        elif forecast_dir in ["BELOW", "DOWN", "NO"]:
            direction = "NO"
        elif forecast_dir == "PASS":
            raise HTTPException(
                status_code=400,
                detail=f"Force AI blocked: Model verdict for {asset} is PASS. Market conditions are not favorable for entry."
            )
        else:
            bias = str(analysis.get("direction", "")).upper().strip()
            if "UP" in bias or "BULLISH" in bias:
                direction = "YES"
            elif "DOWN" in bias or "BEARISH" in bias:
                direction = "NO"
            else:
                pre_dir = str(forecast.get("pre_gate_direction", "")).upper().strip()
                if pre_dir in ["ABOVE", "UP", "YES"]:
                    direction = "YES"
                elif pre_dir in ["BELOW", "DOWN", "NO"]:
                    direction = "NO"
                else:
                    ml_p = float(forecast.get("predicted_probability") or forecast.get("ml_prob") or 0.5)
                    if ml_p > 0.50:
                        direction = "YES"
                    elif ml_p < 0.50:
                        direction = "NO"
                    else:
                        conf = float(analysis.get("confluence_score", 50.0))
                        direction = "YES" if conf >= 50.0 else "NO"

    if not market or market.get("status") != "active":
        raise HTTPException(status_code=400, detail=f"No active KX{asset}15M market found.")

    uid = current_user["id"]
    with _force_ml_lock:
        now_t = time.time()
        if now_t - _force_ml_last.get(uid, 0) < 5:
            raise HTTPException(status_code=429, detail="Force AI was just used. Wait a moment before trying again.")
        if any(t.get("ticker") == market.get("ticker") and t.get("reason") == "FORCE_ML_COPY" and t.get("status") == "OPEN"
               for t in _TS.get_recent_trades(uid, limit=10)):
            raise HTTPException(status_code=400, detail="You already have an open Force AI trade on this market.")
        _force_ml_last[uid] = now_t

    try:
        close_time_str = market.get("close_time", "")
        if close_time_str:
            import datetime as dt_mod
            ct = dt_mod.datetime.fromisoformat(close_time_str.replace("Z", "+00:00"))
            sec_left = (ct - dt_mod.datetime.now(dt_mod.timezone.utc)).total_seconds()
            if sec_left < 45:
                raise HTTPException(status_code=400, detail=f"Contract expires in {int(sec_left)}s (< 45s remaining). New entries blocked for expiration safety.")

        raw_price = market.get("yes_ask" if direction == "YES" else "no_ask")
        price = float(raw_price) if raw_price is not None else 0.0
        if price < 0.01 or price > 0.99:
            raise HTTPException(status_code=400, detail=f"Contract price (${price:.2f}) outside executable bounds ($0.01 - $0.99).")
            
        mode = _resolve_crypto_mode(current_user)
        user_id = current_user["id"]
        risk_amount = float(current_user.get("paper_trade_size_dollars", 2.0) if mode == "PAPER" else current_user.get("trade_size_dollars", 2.0))
        count = int(risk_amount / max(0.01, price))
        while count > 0 and (count * price + kalshi_order_fee(price, count)) > risk_amount:
            count -= 1
        if count < 1:
            raise HTTPException(status_code=400, detail=f"Contract price (${price:.2f}) exceeds configured trade size (${risk_amount:.2f}).")
        trade_id = str(uuid.uuid4())
        
        if mode == "LIVE":
            kt = _get_user_kalshi_trader(current_user)
            bal_res = kt.get_balance(force_refresh=False)
            if not bal_res.get("success"):
                raise HTTPException(status_code=400, detail="Failed to get live balance.")
                
            avail_bal = float(bal_res.get("balance_dollars", 0.0))
            if avail_bal < price:
                raise HTTPException(status_code=400, detail=f"Insufficient live Kalshi balance (${avail_bal:.2f}) to purchase 1 contract at ${price:.2f}.")
                
            risk_amount = min(risk_amount, avail_bal)
            count = max(1, int(risk_amount / max(0.01, price)))
            while count > 1 and (count * price + kalshi_order_fee(price, count)) > risk_amount:
                count -= 1
                
            res = kt.place_order(
                ticker=market.get("ticker"),
                side="yes" if direction == "YES" else "no",
                count=count,
                limit_price_dollars=price,
                dry_run=False,
                available_balance=avail_bal,
                is_manual=True,
            )
            if not res.get("success"):
                raise HTTPException(status_code=400, detail=f"Order failed: {res.get('error')}")
            count = _filled_count(res, count)
            price = float(res.get("filled_price", price) or price)
            trade_id = str(res.get("client_order_id", trade_id))
        else:
            cost = count * price + kalshi_order_fee(price, count)
            if not deduct_user_paper_balance(user_id, cost):
                avail_bal = float(current_user.get("paper_balance", 500.0))
                raise HTTPException(status_code=400, detail=f"Insufficient paper balance. Cost: ${cost:.2f}, Bal: ${avail_bal:.2f}")
    except HTTPException:
        with _force_ml_lock:
            _force_ml_last.pop(uid, None)
        raise

    now_est = datetime.datetime.now(ZoneInfo("America/New_York")).isoformat()
    trade_record = {
        "id": trade_id,
        "ticker": market.get("ticker"),
        "asset": asset,
        "side": direction,
        "direction": direction,
        "count": count,
        "entry_price": price,
        "status": "OPEN",
        "pnl": 0.0,
        "timestamp": now_est,
        "mode": mode,
        "reason": "FORCE_ML_COPY",
        "trading_style": current_user.get("trading_style", "AUTO"),
        "signal_source": current_user.get("signal_source", "RL_DQN"),
        "strike": market.get("target_price") or market.get("strike_price") or market.get("floor_strike"),
        "market_snapshot": json.dumps(market),
    }
    TradeStore.insert_trade(user_id, trade_record)
    with _live_balance_lock:
        _live_balance_cache.pop(user_id, None)
    return {"success": True, "count": count, "side": direction, "price": price, "asset": asset, "trade": trade_record}


@router.post("/trade/reverse")
def reverse_trade(
    req: Optional[ReverseTradeRequest] = Body(default=None),
    current_user: dict = Depends(get_current_user),
):
    """1-Click manual reverse of the user's active crypto position."""
    from concurrent.futures import ThreadPoolExecutor

    user_id = current_user["id"]
    mode = _resolve_crypto_mode(current_user)
    req_asset = str(req.asset).upper().strip() if req and req.asset else None

    # 1. Fetch user's open crypto trades matching the active CRYPTO mode
    open_trades = [
        t for t in TradeStore.get_open_trades(user_id)
        if t.get("status") == "OPEN"
        and str(t.get("mode", "PAPER")).upper() == mode
        and str(t.get("ticker", "")).upper().startswith(("KXBTC", "KXSOL", "KXDOGE", "KXGOLD", "KXNDQ"))
    ]
    if not open_trades:
        raise HTTPException(status_code=400, detail=f"No open crypto positions in {mode} mode to reverse. Place a trade first!")

    matching_asset = [t for t in open_trades if req_asset and _asset_from_ticker(t.get("ticker"), t.get("asset")) == req_asset] if req_asset else []
    last_trade = (matching_asset or open_trades)[-1]
    target_asset = _asset_from_ticker(last_trade.get("ticker"), last_trade.get("asset")) or req_asset or "BTC"

    curr_side = str(last_trade.get("side", "")).upper()
    if curr_side not in ["YES", "NO"]:
        curr_dir = str(last_trade.get("direction", "")).upper()
        curr_side = "YES" if curr_dir in ["ABOVE", "BUY", "YES"] else "NO"
    opposite_side = "NO" if curr_side == "YES" else "YES"

    kt = _get_user_kalshi_trader(current_user, "Invalid kalshi keys for live reversal.") if mode == "LIVE" else None

    # 2 & 3. Close active crypto position(s) AND fetch next active market in parallel
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_close = pool.submit(_close_user_crypto_trades, user_id, mode, current_user, kt=kt, trades=open_trades)
        f_market = pool.submit(get_kalshi_15m_market, series_ticker=f"KX{target_asset}15M", min_seconds_left=45)
        try:
            f_close.result()
        except Exception as e:
            logger.warning(f"Error during reverse closing previous trades: {e}")
        market = f_market.result()

    if not market or market.get("status") != "active":
        raise HTTPException(status_code=400, detail=f"Position closed, but no active KX{target_asset}15M contract found to reverse into.")

    close_time_str = market.get("close_time", "")
    if close_time_str:
        try:
            import datetime as dt_mod
            ct = dt_mod.datetime.fromisoformat(close_time_str.replace("Z", "+00:00"))
            sec_left = (ct - dt_mod.datetime.now(dt_mod.timezone.utc)).total_seconds()
            if sec_left < 45:
                raise HTTPException(status_code=400, detail=f"Position closed, but contract expires in {int(sec_left)}s. Reverse entries blocked near expiration.")
        except HTTPException:
            raise
        except Exception as e:
            logger.warning(f"Error checking close time: {e}")

    raw_price = market.get("yes_ask" if opposite_side == "YES" else "no_ask")
    price = float(raw_price) if raw_price is not None else 0.0
    if price < 0.01 or price > 0.99:
        raise HTTPException(status_code=400, detail=f"Position closed, but opposite ask price (${price:.2f}) is outside valid trading bounds.")

    risk_amount = float(current_user.get("paper_trade_size_dollars", 2.0) if mode == "PAPER" else current_user.get("trade_size_dollars", 2.0))
    prev_count = int(float(last_trade.get("count", 0) or 0))
    count = prev_count if prev_count > 0 else int(risk_amount / max(0.01, price))
    budget_cap = risk_amount * 1.5 if prev_count > 0 else risk_amount
    while count > 0 and (count * price + kalshi_order_fee(price, count)) > budget_cap:
        count -= 1
    if count < 1:
        count = 1

    trade_id = str(uuid.uuid4())
    now_est = datetime.datetime.now(ZoneInfo("America/New_York")).isoformat()
    trade_rec = {
        "id": trade_id,
        "mode": mode,
        "asset": target_asset,
        "direction": opposite_side,
        "side": opposite_side,
        "entry_price": price,
        "count": count,
        "timestamp": now_est,
        "status": "OPEN",
        "pnl": 0.0,
        "reason": "REVERSAL",
        "ticker": market.get("ticker"),
        "trading_style": current_user.get("trading_style", "AUTO"),
        "signal_source": current_user.get("signal_source", "BLEND"),
        "is_reversal": True,
        "is_reverse": True,
        "strike": market.get("target_price") or market.get("strike_price") or market.get("floor_strike"),
        "market_snapshot": json.dumps(market),
    }

    if mode == "LIVE":
        bal_res = kt.get_balance(force_refresh=False)
        avail_bal = float(bal_res.get("balance_dollars", 0.0)) if bal_res.get("success") else None
        if avail_bal is not None:
            order_cost = count * price + kalshi_order_fee(price, count)
            if avail_bal < order_cost:
                raise HTTPException(status_code=400, detail=f"Insufficient live balance (${avail_bal:.2f}) for reversal (${order_cost:.2f}).")

        res = kt.place_order(
            ticker=market.get("ticker"),
            side="yes" if opposite_side == "YES" else "no",
            count=count,
            limit_price_dollars=price,
            dry_run=False,
            available_balance=avail_bal,
            is_manual=True,
        )
        if not res.get("success"):
            raise HTTPException(status_code=400, detail=f"Live order failed: {res.get('error')}")

        trade_rec["entry_price"] = float(res.get("filled_price", price))
        trade_rec["id"] = str(res.get("client_order_id", trade_id))
        trade_rec["count"] = _filled_count(res, count)
    else:
        cost = count * price + kalshi_order_fee(price, count)
        if not deduct_user_paper_balance(user_id, cost):
            avail_bal = float(current_user.get("paper_balance", 500.0))
            raise HTTPException(status_code=400, detail=f"Insufficient paper balance for reversal. Cost: ${cost:.2f}, Bal: ${avail_bal:.2f}")

    TradeStore.insert_trade(user_id, trade_rec)
    with _live_balance_lock:
        _live_balance_cache.pop(user_id, None)

    return {
        "success": True,
        "side": opposite_side,
        "count": trade_rec["count"],
        "price": trade_rec["entry_price"],
        "asset": target_asset,
        "trade": trade_rec,
    }


def get_optional_user(
    authorization: Optional[str] = Header(None),
    saas_token: Optional[str] = Cookie(None)
):
    """Extract authenticated user if bearer token or cookie is provided, otherwise return None."""
    token = None
    if authorization and authorization.startswith("Bearer "):
        parts = authorization.split(" ")
        if len(parts) > 1:
            cand = parts[1].strip()
            if cand and cand.lower() not in ("null", "undefined", "none"):
                token = cand
    if not token and saas_token:
        cand = saas_token.strip()
        if cand and cand.lower() not in ("null", "undefined", "none"):
            token = cand

    if not token:
        return None
    try:
        payload = decode_jwt_token(token)
        if not payload or not payload.get("user_id"):
            return None
        return get_user_by_id(payload["user_id"])
    except (ValueError, TypeError, KeyError) as e:
        logger.warning(f"Failed to get optional user: {e}")
        return None


@router.get("/community")
def get_community_leaderboard(
    universe: Optional[str] = Query(None),
    mode: Optional[str] = Query(None),
    current_user: Optional[dict] = Depends(get_optional_user)
):
    """
    Public / Authenticated Social Community Leaderboard with Multi-Universe Segmentation.
    Aggregates active user profiles with sanitized trading performance stats:
    Segmented across CRYPTO (BTC-only), SPORTS (Combos & Props), and INVESTMENTS (Stocks & Options).
    Sensitive data (passwords, private keys, API key IDs) is strictly excluded.
    """
    from backend.database.models import get_user_universe_mode
    active_users = get_all_active_users()
    requesting_user_id = current_user.get("id") if current_user else None

    users_data = []
    total_trades_all = 0
    total_wins_all = 0
    total_closed_all = 0

    univ_param = (universe or "ALL").upper().strip()
    mode_param = (mode or "ALL").upper().strip()

    for u in active_users:
        uid = u["id"]

        # Universe-segmented stats from SQL (BTC-only for Crypto, Sports, Investments)
        u_stats = TradeStore.get_universe_closed_stats(uid)
        ps = u_stats.get("PAPER", {})
        ls = u_stats.get("LIVE", {})

        c_p = ps.get("CRYPTO", {})
        c_l = ls.get("CRYPTO", {})
        s_p = ps.get("SPORTS", {})
        s_l = ls.get("SPORTS", {})
        i_p = ps.get("INVESTMENTS", {})
        i_l = ls.get("INVESTMENTS", {})
        t_p = ps.get("TOTAL", {})
        t_l = ls.get("TOTAL", {})

        c_mode = get_user_universe_mode(u, "CRYPTO")
        s_mode = get_user_universe_mode(u, "SPORTS")
        i_mode = get_user_universe_mode(u, "INVESTMENTS")

        open_list = TradeStore.get_open_trades(uid)
        open_by_univ = {"CRYPTO": 0, "SPORTS": 0, "INVESTMENTS": 0}
        for ot in open_list:
            tk = str(ot.get("ticker") or "").upper()
            asset = str(ot.get("asset") or "").upper()
            if ot.get("sport") or ("KX" in tk and any(sp in tk for sp in ("NBA", "NFL", "MLB", "NHL", "SOC", "WTA", "ATP", "UFC", "MMA", "TEN", "KBO", "NPB"))):
                open_by_univ["SPORTS"] += 1
            elif tk.startswith("RH-") or asset in ("INVESTMENTS", "STOCK", "OPTION", "EQUITY"):
                open_by_univ["INVESTMENTS"] += 1
            elif "BTC" in tk or asset == "BTC":
                open_by_univ["CRYPTO"] += 1

        universes = {
            "CRYPTO": {
                "mode": c_mode,
                "paper_pnl": round(float(c_p.get("pnl", 0.0)), 2),
                "paper_trades": int(c_p.get("closed", 0)),
                "paper_wins": int(c_p.get("wins", 0)),
                "paper_losses": int(c_p.get("losses", 0)),
                "paper_win_rate": round(int(c_p.get("wins", 0)) / int(c_p.get("closed", 0)) * 100, 1) if c_p.get("closed", 0) else 0.0,
                "live_pnl": round(float(c_l.get("pnl", 0.0)), 2),
                "live_trades": int(c_l.get("closed", 0)),
                "live_wins": int(c_l.get("wins", 0)),
                "live_losses": int(c_l.get("losses", 0)),
                "live_win_rate": round(int(c_l.get("wins", 0)) / int(c_l.get("closed", 0)) * 100, 1) if c_l.get("closed", 0) else 0.0,
                "total_pnl": round(float(c_p.get("pnl", 0.0)) + float(c_l.get("pnl", 0.0)), 2),
                "total_trades": int(c_p.get("closed", 0)) + int(c_l.get("closed", 0)),
                "total_wins": int(c_p.get("wins", 0)) + int(c_l.get("wins", 0)),
                "total_losses": int(c_p.get("losses", 0)) + int(c_l.get("losses", 0)),
                "win_rate": round((int(c_p.get("wins", 0)) + int(c_l.get("wins", 0))) / (int(c_p.get("closed", 0)) + int(c_l.get("closed", 0))) * 100, 1) if (int(c_p.get("closed", 0)) + int(c_l.get("closed", 0))) else 0.0,
                "open_trades": open_by_univ["CRYPTO"],
            },
            "SPORTS": {
                "mode": s_mode,
                "paper_pnl": round(float(s_p.get("pnl", 0.0)), 2),
                "paper_trades": int(s_p.get("closed", 0)),
                "paper_wins": int(s_p.get("wins", 0)),
                "paper_losses": int(s_p.get("losses", 0)),
                "paper_win_rate": round(int(s_p.get("wins", 0)) / int(s_p.get("closed", 0)) * 100, 1) if s_p.get("closed", 0) else 0.0,
                "live_pnl": round(float(s_l.get("pnl", 0.0)), 2),
                "live_trades": int(s_l.get("closed", 0)),
                "live_wins": int(s_l.get("wins", 0)),
                "live_losses": int(s_l.get("losses", 0)),
                "live_win_rate": round(int(s_l.get("wins", 0)) / int(s_l.get("closed", 0)) * 100, 1) if s_l.get("closed", 0) else 0.0,
                "total_pnl": round(float(s_p.get("pnl", 0.0)) + float(s_l.get("pnl", 0.0)), 2),
                "total_trades": int(s_p.get("closed", 0)) + int(s_l.get("closed", 0)),
                "total_wins": int(s_p.get("wins", 0)) + int(s_l.get("wins", 0)),
                "total_losses": int(s_p.get("losses", 0)) + int(s_l.get("losses", 0)),
                "win_rate": round((int(s_p.get("wins", 0)) + int(s_l.get("wins", 0))) / (int(s_p.get("closed", 0)) + int(s_l.get("closed", 0))) * 100, 1) if (int(s_p.get("closed", 0)) + int(s_l.get("closed", 0))) else 0.0,
                "open_trades": open_by_univ["SPORTS"],
            },
            "INVESTMENTS": {
                "mode": i_mode,
                "paper_pnl": round(float(i_p.get("pnl", 0.0)), 2),
                "paper_trades": int(i_p.get("closed", 0)),
                "paper_wins": int(i_p.get("wins", 0)),
                "paper_losses": int(i_p.get("losses", 0)),
                "paper_win_rate": round(int(i_p.get("wins", 0)) / int(i_p.get("closed", 0)) * 100, 1) if i_p.get("closed", 0) else 0.0,
                "live_pnl": round(float(i_l.get("pnl", 0.0)), 2),
                "live_trades": int(i_l.get("closed", 0)),
                "live_wins": int(i_l.get("wins", 0)),
                "live_losses": int(i_l.get("losses", 0)),
                "live_win_rate": round(int(i_l.get("wins", 0)) / int(i_l.get("closed", 0)) * 100, 1) if i_l.get("closed", 0) else 0.0,
                "total_pnl": round(float(i_p.get("pnl", 0.0)) + float(i_l.get("pnl", 0.0)), 2),
                "total_trades": int(i_p.get("closed", 0)) + int(i_l.get("closed", 0)),
                "total_wins": int(i_p.get("wins", 0)) + int(i_l.get("wins", 0)),
                "total_losses": int(i_p.get("losses", 0)) + int(i_l.get("losses", 0)),
                "win_rate": round((int(i_p.get("wins", 0)) + int(i_l.get("wins", 0))) / (int(i_p.get("closed", 0)) + int(i_l.get("closed", 0))) * 100, 1) if (int(i_p.get("closed", 0)) + int(i_l.get("closed", 0))) else 0.0,
                "open_trades": open_by_univ["INVESTMENTS"],
            }
        }

        paper_closed_n = int(t_p.get("closed", 0))
        live_closed_n = int(t_l.get("closed", 0))
        paper_wins = int(t_p.get("wins", 0))
        paper_losses = int(t_p.get("losses", 0))
        live_wins = int(t_l.get("wins", 0))
        live_losses = int(t_l.get("losses", 0))
        paper_net_pnl = round(float(t_p.get("pnl", 0.0)), 2)
        live_net_pnl = round(float(t_l.get("pnl", 0.0)), 2)
        paper_win_rate = round(paper_wins / paper_closed_n * 100, 1) if paper_closed_n else 0.0
        live_win_rate = round(live_wins / live_closed_n * 100, 1) if live_closed_n else 0.0

        wins = paper_wins + live_wins
        losses = paper_losses + live_losses
        closed_count = paper_closed_n + live_closed_n
        total_trades = closed_count + len(open_list)
        win_rate = round((wins / closed_count * 100), 1) if closed_count > 0 else 0.0
        net_pnl = round(paper_net_pnl + live_net_pnl, 2)
        avg_pnl = round(net_pnl / closed_count, 2) if closed_count > 0 else 0.0

        total_trades_all += total_trades
        total_wins_all += wins
        total_closed_all += closed_count

        uname = u.get("username", "Trader")
        initials = (uname[:2] if len(uname) >= 2 else uname).upper()
        strategy_perf = TradeStore.get_strategy_performance(uid)

        users_data.append({
            "id": uid,
            "username": uname,
            "profile_pic": u.get("profile_pic"),
            "initials": initials,
            "role": u.get("role", "user"),
            "target_asset": u.get("target_asset", "BTC"),
            "trading_universe": u.get("trading_universe", "CRYPTO"),
            "universe_modes": {"CRYPTO": c_mode, "SPORTS": s_mode, "INVESTMENTS": i_mode},
            "universes": universes,
            "trading_style": u.get("trading_style", "AUTO"),
            "trading_mode": u.get("trading_mode", "PAPER"),
            "ai_enabled": bool(u.get("ai_enabled", 1)),
            "signal_source": u.get("signal_source", "RL_DQN"),
            "model_choice": u.get("model_choice", "RL_DQN"),
            "stop_loss_pct": u.get("stop_loss_pct", 75.0),
            "take_profit_pct": u.get("take_profit_pct", 50.0),
            "take_profit_enabled": bool(u.get("take_profit_enabled", 1)),
            "trailing_stop_enabled": bool(u.get("trailing_stop_enabled", 0)),
            "second_entry_enabled": bool(u.get("second_entry_enabled", 0)),
            "reentry_after_stop_loss": bool(u.get("reentry_after_stop_loss", 0)),
            "total_trades": total_trades,
            "open_trades": len(open_list),
            "closed_trades": closed_count,
            "wins": wins,
            "losses": losses,
            "win_rate": win_rate,
            "net_pnl": net_pnl,
            "avg_pnl": avg_pnl,
            "strategy_performance": strategy_perf,
            "paper_trades": paper_closed_n,
            "paper_wins": paper_wins,
            "paper_losses": paper_losses,
            "paper_win_rate": paper_win_rate,
            "paper_net_pnl": paper_net_pnl,
            "live_trades": live_closed_n,
            "live_wins": live_wins,
            "live_losses": live_losses,
            "live_win_rate": live_win_rate,
            "live_net_pnl": live_net_pnl,
            "is_self": bool(requesting_user_id and requesting_user_id == uid)
        })

    # Sort default by requested universe / mode or Net PnL
    def _sort_key(x):
        if univ_param in ("CRYPTO", "SPORTS", "INVESTMENTS"):
            u_info = x["universes"].get(univ_param, {})
            if mode_param == "PAPER":
                return (u_info.get("paper_pnl", 0.0), u_info.get("paper_win_rate", 0.0), u_info.get("paper_trades", 0))
            elif mode_param == "LIVE":
                return (u_info.get("live_pnl", 0.0), u_info.get("live_win_rate", 0.0), u_info.get("live_trades", 0))
            return (u_info.get("total_pnl", 0.0), u_info.get("win_rate", 0.0), u_info.get("total_trades", 0))
        if mode_param == "PAPER":
            return (x["paper_net_pnl"], x["paper_win_rate"], x["paper_trades"])
        elif mode_param == "LIVE":
            return (x["live_net_pnl"], x["live_win_rate"], x["live_trades"])
        return (x["net_pnl"], x["win_rate"], x["total_trades"])

    users_data.sort(key=_sort_key, reverse=True)

    for idx, usr in enumerate(users_data, start=1):
        usr["rank"] = idx

    top_trader = users_data[0]["username"] if users_data else None
    top_pnl = users_data[0]["net_pnl"] if users_data else 0.0
    community_win_rate = round((total_wins_all / total_closed_all * 100), 1) if total_closed_all > 0 else 0.0

    total_live_pnl = round(sum(u.get("live_net_pnl", 0.0) for u in users_data), 2)
    total_paper_pnl = round(sum(u.get("paper_net_pnl", 0.0) for u in users_data), 2)
    total_live_trades = sum(u.get("live_trades", 0) for u in users_data)
    total_paper_trades = sum(u.get("paper_trades", 0) for u in users_data)

    # Per-universe community metrics
    crypto_paper_pnl = round(sum(u["universes"]["CRYPTO"]["paper_pnl"] for u in users_data), 2)
    crypto_live_pnl = round(sum(u["universes"]["CRYPTO"]["live_pnl"] for u in users_data), 2)
    crypto_trades = sum(u["universes"]["CRYPTO"]["total_trades"] for u in users_data)
    crypto_wins = sum(u["universes"]["CRYPTO"]["total_wins"] for u in users_data)

    sports_paper_pnl = round(sum(u["universes"]["SPORTS"]["paper_pnl"] for u in users_data), 2)
    sports_live_pnl = round(sum(u["universes"]["SPORTS"]["live_pnl"] for u in users_data), 2)
    sports_trades = sum(u["universes"]["SPORTS"]["total_trades"] for u in users_data)
    sports_wins = sum(u["universes"]["SPORTS"]["total_wins"] for u in users_data)

    inv_paper_pnl = round(sum(u["universes"]["INVESTMENTS"]["paper_pnl"] for u in users_data), 2)
    inv_live_pnl = round(sum(u["universes"]["INVESTMENTS"]["live_pnl"] for u in users_data), 2)
    inv_trades = sum(u["universes"]["INVESTMENTS"]["total_trades"] for u in users_data)
    inv_wins = sum(u["universes"]["INVESTMENTS"]["total_wins"] for u in users_data)

    return {
        "success": True,
        "summary": {
            "total_traders": len(users_data),
            "total_trades": total_trades_all,
            "community_win_rate": community_win_rate,
            "top_trader": top_trader,
            "top_pnl": top_pnl,
            "total_live_pnl": total_live_pnl,
            "total_paper_pnl": total_paper_pnl,
            "total_live_trades": total_live_trades,
            "total_paper_trades": total_paper_trades,
            "universes": {
                "CRYPTO": {
                    "paper_pnl": crypto_paper_pnl,
                    "live_pnl": crypto_live_pnl,
                    "total_pnl": round(crypto_paper_pnl + crypto_live_pnl, 2),
                    "total_trades": crypto_trades,
                    "win_rate": round(crypto_wins / crypto_trades * 100, 1) if crypto_trades else 0.0
                },
                "SPORTS": {
                    "paper_pnl": sports_paper_pnl,
                    "live_pnl": sports_live_pnl,
                    "total_pnl": round(sports_paper_pnl + sports_live_pnl, 2),
                    "total_trades": sports_trades,
                    "win_rate": round(sports_wins / sports_trades * 100, 1) if sports_trades else 0.0
                },
                "INVESTMENTS": {
                    "paper_pnl": inv_paper_pnl,
                    "live_pnl": inv_live_pnl,
                    "total_pnl": round(inv_paper_pnl + inv_live_pnl, 2),
                    "total_trades": inv_trades,
                    "win_rate": round(inv_wins / inv_trades * 100, 1) if inv_trades else 0.0
                }
            }
        },
        "users": users_data
    }


@router.post("/community/copy_settings/{target_user_id}")
@router.post("/social/copy_settings/{target_user_id}")
def copy_community_user_settings(
    target_user_id: int, 
    current_user: dict = Depends(get_current_user)
):
    """
    Copy all trading strategy, risk limits, and AI model settings from target_user_id
    to the current authenticated user's account.
    Trade size (trade_size_dollars and trade_size_pct) is STRICTLY PRESERVED on the caller's account.
    """

    caller_id = current_user["id"]
    if int(caller_id) == int(target_user_id):
        raise HTTPException(status_code=400, detail="Cannot copy settings from your own account.")

    source_user = get_user_by_id(target_user_id)
    if not source_user:
        raise HTTPException(status_code=404, detail="Target trader not found.")

    try:
        result = copy_user_settings(source_user_id=target_user_id, target_user_id=caller_id)
    except ValueError as ve:
        logger.warning(f"ValueError while copying settings: {ve}")
        raise HTTPException(status_code=400, detail=str(ve))
    except (sqlite3.OperationalError, KeyError, TypeError) as e:
        logger.error(f"Database/Type error copying settings: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to copy settings: {str(e)}")

    return {
        "success": True,
        "message": f"Successfully copied strategy and settings from @{source_user['username']}! (Trade size preserved)",
        "result": result
    }


_COMMUNITY_REACTIONS: Dict[str, Dict[str, int]] = {}

class ReactionRequest(BaseModel):
    trade_id: str
    reaction: str

@router.get("/community/activity")
def get_community_activity():
    """Returns recent notable trades across all community members for the Battle Tape ticker."""
    activity = TradeStore.get_community_activity(limit=25)
    for a in activity:
        tid = a["trade_id"]
        a["reactions"] = _COMMUNITY_REACTIONS.get(tid, {})
    return {"success": True, "activity": activity}

@router.post("/community/react")
def post_community_reaction(req: ReactionRequest, current_user: Optional[dict] = Depends(get_optional_user)):
    """Add a reaction (e.g. 🔥, 🚀, 💀, 🍿, 🫡) to a community trade."""
    allowed = ["🔥", "🚀", "💀", "🍿", "🫡"]
    if req.reaction not in allowed:
        raise HTTPException(status_code=400, detail="Invalid reaction emoji.")
    if req.trade_id not in _COMMUNITY_REACTIONS:
        _COMMUNITY_REACTIONS[req.trade_id] = {emoji: 0 for emoji in allowed}
    _COMMUNITY_REACTIONS[req.trade_id][req.reaction] = _COMMUNITY_REACTIONS[req.trade_id].get(req.reaction, 0) + 1
    return {
        "success": True,
        "trade_id": req.trade_id,
        "reaction": req.reaction,
        "count": _COMMUNITY_REACTIONS[req.trade_id][req.reaction],
        "reactions": _COMMUNITY_REACTIONS[req.trade_id]
    }

@router.get("/user/equity")
def get_user_equity_curve(current_user: dict = Depends(get_current_user)):
    """Returns the cumulative equity curve points and drawdown statistics for the user."""
    equity = TradeStore.get_equity_curve(current_user["id"], limit=120)
    return {"success": True, "equity": equity}

@router.get("/user/quests")
def get_user_quests(current_user: dict = Depends(get_current_user)):
    """Returns daily quests, current XP, level, and earned achievement badges."""
    quests = TradeStore.get_user_quests_and_badges(current_user["id"])
    return {"success": True, "quests": quests}



class TicketRequest(BaseModel):
    issue_text: str

@router.post("/tickets")
def create_ticket(req: TicketRequest, current_user: dict = Depends(get_current_user)):

    conn = get_db_connection()
    now_est = datetime.datetime.now(ZoneInfo("America/New_York")).isoformat()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO support_tickets (user_id, username, issue_text, created_at)
            VALUES (?, ?, ?, ?)
        """, (current_user['id'], current_user['username'], req.issue_text, now_est))
        conn.commit()
        return {"success": True, "message": "Ticket submitted successfully."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class ProfileRequest(BaseModel):
    profile_name: str
    settings_json: str

@router.get("/profiles")
def get_profiles(current_user: dict = Depends(get_current_user)):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id, profile_name, settings_json, created_at FROM user_profiles WHERE user_id = ? ORDER BY id DESC", (current_user['id'],))
    profiles = [dict(r) for r in cursor.fetchall()]
    return {"success": True, "profiles": profiles}

@router.post("/profiles")
def create_profile(req: ProfileRequest, current_user: dict = Depends(get_current_user)):

    conn = get_db_connection()
    now_est = datetime.datetime.now(ZoneInfo("America/New_York")).isoformat()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO user_profiles (user_id, profile_name, settings_json, created_at)
            VALUES (?, ?, ?, ?)
        """, (current_user['id'], req.profile_name, req.settings_json, now_est))
        conn.commit()
        return {"success": True, "message": "Profile saved."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.delete("/profiles/{profile_id}")
def delete_profile(profile_id: int, current_user: dict = Depends(get_current_user)):
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM user_profiles WHERE id = ? AND user_id = ?", (profile_id, current_user['id']))
        conn.commit()
        return {"success": True}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/kalshi/exchange_balances")
def get_kalshi_exchange_balances(current_user: dict = Depends(get_current_user)):
    """Fetch live per-exchange balance breakdown from Kalshi for the current user."""
    if not current_user.get('kalshi_key_id') or not current_user.get('kalshi_priv_key_encrypted'):
        return {
            "success": False,
            "error": "No Kalshi API credentials linked.",
            "total_balance": 0.0,
            "exchanges": []
        }
    priv = decrypt_kalshi_key(current_user['kalshi_priv_key_encrypted'])
    if not priv:
        raise HTTPException(status_code=400, detail="Could not decrypt Kalshi private key.")
    kt = KalshiTrader(key_id=current_user['kalshi_key_id'], private_key_pem=priv, fail_fast=True)
    if not kt.is_authenticated():
        raise HTTPException(status_code=400, detail="Kalshi authentication failed. Check your API credentials.")
    
    breakdown = kt.get_exchange_breakdown(force_refresh=True)
    return breakdown

@router.post("/kalshi/transfer")
def transfer_kalshi_exchange_funds(req: ExchangeTransferRequest, current_user: dict = Depends(get_current_user)):
    """Transfer funds between Kalshi exchange matching engine shards (e.g. Shard 0 -> Shard 2)."""
    if not current_user.get('kalshi_key_id') or not current_user.get('kalshi_priv_key_encrypted'):
        raise HTTPException(status_code=400, detail="No Kalshi API credentials linked. Please add your credentials in Settings.")
    priv = decrypt_kalshi_key(current_user['kalshi_priv_key_encrypted'])
    if not priv:
        raise HTTPException(status_code=400, detail="Could not decrypt Kalshi private key.")
    kt = KalshiTrader(key_id=current_user['kalshi_key_id'], private_key_pem=priv, fail_fast=True)
    if not kt.is_authenticated():
        raise HTTPException(status_code=400, detail="Kalshi authentication failed.")
    
    res = kt.transfer_between_exchanges(
        source_exchange=req.source_exchange,
        destination_exchange=req.destination_exchange,
        amount_dollars=req.amount_dollars
    )
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error", "Transfer failed."))
    
    # Invalidate live balance cache
    user_id = current_user["id"]
    with _live_balance_lock:
        _live_balance_cache.pop(user_id, None)
        
    return res


from backend.database.trade_store import daily_limit_reason
import json as _json
from backend.database.trade_store import _trade_epoch
from backend.btc.auto_executor.saas_broadcaster import SIGNAL_SNAPSHOT_PATH, _snapshot_key
from backend.btc.kalshi_client import get_kalshi_15m_market, get_kalshi_market_by_ticker
from backend.database.trade_store import TradeStore
from backend.btc.fees import calculate_realized_edge_cents
from backend.auth.security import decrypt_kalshi_key
from backend.btc.kalshi_trader import KalshiTrader
from backend.database.models import update_user_trading_mode


# Allowed profile picture types: extension -> media type. Files are re-validated by
# their magic bytes, so an .html/.svg/script upload can never be stored or served.
PROFILE_PIC_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                     ".gi": "image/gi", ".webp": "image/webp"}
PROFILE_PIC_MAX_BYTES = 15 * 1024 * 1024   # phone photos are often 3-8 MB; they are shrunk below
PROFILE_PIC_SIZE = 256                      # stored avatars are 256x256
PROFILE_PIC_MIN_SIDE = 32

# HEIC/HEIF (iPhone and Mac photos) are read through the optional pillow-heif package:
#   .venv\Scripts\python.exe -m pip install pillow-heif
try:
    from pillow_heif import register_heif_opener as _register_heif_opener
    _register_heif_opener()
    HEIF_SUPPORTED = True
except Exception:  # not installed (or failed to load) -> HEIC uploads get a clear message
    HEIF_SUPPORTED = False

_HEIF_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"hevm", b"hevs", b"mif1", b"msf1"}


def _sniff_image_ext(head: bytes):
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return ".gi"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    if head[4:8] == b"ftyp" and head[8:12] in _HEIF_BRANDS:
        return ".heic"
    return None


def _make_avatar(data: bytes):
    """Decode an uploaded image and return (bytes, ext) for a square avatar.
    If it's an animated GIF/WEBP, we keep it animated by bypassing the static crop."""

    from PIL import Image, ImageOps

    img = Image.open(io.BytesIO(data))
    
    # If it's an animated GIF or WEBP, keep it animated by bypassing the static crop
    is_animated = getattr(img, "is_animated", False)
    if is_animated and img.format in ("GIF", "WEBP"):
        ext = ".gi" if img.format == "GIF" else ".webp"
        return data, ext

    img.seek(0)                        # first frame of animated GIF/WebP
    img = ImageOps.exif_transpose(img)  # phone photos store rotation in EXIF
    if min(img.size) < PROFILE_PIC_MIN_SIDE:
        raise ValueError("too_small")
    img = ImageOps.fit(img, (PROFILE_PIC_SIZE, PROFILE_PIC_SIZE), method=Image.Resampling.LANCZOS)
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGBA")
    out = io.BytesIO()
    img.save(out, format="WEBP", quality=85)
    return out.getvalue(), ".webp"

@router.post("/profile/picture")
async def upload_profile_picture(file: UploadFile = File(...), current_user: dict = Depends(get_current_user)):


    data = await file.read(PROFILE_PIC_MAX_BYTES + 1)
    if len(data) > PROFILE_PIC_MAX_BYTES:
        raise HTTPException(status_code=413, detail="Image too large (max 15 MB).")
    kind = _sniff_image_ext(data[:16])
    if kind is None:
        raise HTTPException(status_code=400, detail="Please choose a JPEG, PNG, GIF, WebP or HEIC photo.")
    if kind == ".heic" and not HEIF_SUPPORTED:
        raise HTTPException(status_code=400, detail="HEIC photos aren't enabled on this server yet. Please pick a JPEG or PNG, or set iPhone Settings > Camera > Formats > Most Compatible.")
    try:
        avatar, ext = await run_in_threadpool(_make_avatar, data)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Image is too small (at least {PROFILE_PIC_MIN_SIDE}x{PROFILE_PIC_MIN_SIDE} pixels).")
    except Exception as e:
        logger.warning(f"[Profile] Unreadable image from user {current_user['id']}: {e}")
        raise HTTPException(status_code=400, detail="That file could not be read as an image.")

    profiles_dir = os.path.join(DATA_DIR, "profiles")
    os.makedirs(profiles_dir, exist_ok=True)
    # Remove any previous picture for this user (any extension)
    for old_ext in PROFILE_PIC_TYPES:
        old_path = os.path.join(profiles_dir, f"user_{current_user['id']}{old_ext}")
        if os.path.exists(old_path):
            try:
                os.remove(old_path)
            except OSError:
                pass
    filename = f"user_{current_user['id']}{ext}"
    tmp_path = os.path.join(profiles_dir, filename + ".tmp")
    with open(tmp_path, "wb") as buffer:
        buffer.write(avatar)
    os.replace(tmp_path, os.path.join(profiles_dir, filename))

    url = f"/profiles/{filename}?v={int(time.time())}"
    conn = get_db_connection()
    try:
        conn.execute("UPDATE users SET profile_pic = ? WHERE id = ?", (url, current_user['id']))
        conn.commit()
    except Exception as e:
        logger.error(f"[Profile] Could not save profile picture for user {current_user['id']}: {e}")
        raise HTTPException(status_code=500, detail="Could not save profile picture.")
    return {"success": True, "url": url}




# ── Web push (trade-won alerts). These used to be registered as /api/auth/api/push/...
# while the page called /api/push/..., and saving crashed (int() of the user dict), so no
# subscription was ever stored. The page now calls /api/auth/push/*.
@router.get("/push/public_key")
def get_vapid_public_key(current_user: dict = Depends(get_current_user)):
    return {"public_key": vapid_public_key()}


@router.post("/push/subscribe")
def subscribe_push(sub: dict, current_user: dict = Depends(get_current_user)):
    if not save_subscription(current_user["id"], sub):
        raise HTTPException(status_code=400, detail="Invalid push subscription.")
    return {"success": True}


@router.get("/push/status")
def push_status(current_user: dict = Depends(get_current_user)):

    return {"success": True, "subscribed": has_subscription(current_user["id"]),
            "configured": bool(vapid_public_key()),
            "notify_trade_results": bool(current_user.get("notify_trade_results", 1))}


@router.post("/push/test")
def push_test(current_user: dict = Depends(get_current_user)):
    if not has_subscription(current_user["id"]):
        raise HTTPException(status_code=400, detail="This device isn't subscribed yet. Tap 'Enable iOS/Web Alerts' first.")
    sent = send_web_push(current_user["id"], "Test notification ✅", "Trade alerts are working on this device.")
    if not sent:
        raise HTTPException(status_code=502, detail="The push service rejected the notification. Disable and re-enable alerts, then try again.")
    return {"success": True, "sent": sent}
@router.get('/trading_tip')
def get_trading_tip(current_user: dict = Depends(get_current_user)):
    trades = TradeStore.get_recent_trades(current_user['id'], limit=100)
    closed = [t for t in trades if t.get('status') != 'OPEN']
    wins = [t for t in closed if float(t.get('pnl', 0)) > 0]
    wr = len(wins) / len(closed) if closed else 0

    style = str(current_user.get('trading_style', 'AUTO')).upper()
    source = str(current_user.get('signal_source', 'BLEND')).upper()
    tp = float(current_user.get('take_profit_pct', 50.0))
    sl = float(current_user.get('stop_loss_pct', 100.0))
    
    tip = ''
    if source == 'RL_SCALPER':
        tip = 'You are running the experimental RL Scalper! Since it takes many fast trades, fees and slippage add up quickly. Keep your Stop Loss tight (around 8%) and Take Profit low (10-12%) to stay profitable.'
    elif style == 'PREDICTION' and sl > 50:
        tip = 'You are using PREDICTION style which forces trades regardless of market chop. Combined with a 100% stop loss, a single bad trade can wipe out multiple wins. Consider switching to AUTO or SNIPER, and tighten your stop loss to 15-20%.'
    elif style == 'CHOP' and tp > 30 and wr < 0.3:
        tip = 'Your CHOP style thrives in low volatility, but setting a Take Profit of 50% is too greedy for flat markets. Lower your Take Profit to 10-15% to secure quick range-bound wins.'
    elif style == 'MOMENTUM_SURFER' and tp > 40 and wr < 0.4:
        tip = 'Momentum Surfer catches fast breakouts, but your high 42% Take Profit might be missing exits before the momentum fades. Try lowering it to 20-25% to drastically improve your win rate.'
    elif tp < 8 and wr < 0.6:
        tip = 'Your Take Profit is extremely tight. While it secures quick wins, it means your winning trades do not pay enough to cover your Stop Loss losses. Try increasing Take Profit to 15-20% so your winners outweigh your losers!'
    else:
        tip = 'Your settings look solid! Keep monitoring your win rate and adjust your Stop Loss / Take Profit dynamically to adapt to changing market volatility.'

    return {'success': True, 'tip': tip}
