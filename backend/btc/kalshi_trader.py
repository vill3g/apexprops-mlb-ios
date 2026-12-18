"""
Kalshi Authenticated Trading Service
Handles RSA-PSS signed API communications, portfolio balance checks,
market discovery for KXBTC15M contracts, and live/paper order execution.
"""

import logging

logger = logging.getLogger(__name__)
import base64
import json
import math
import os
import threading
import time
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, ed25519
from cryptography.hazmat.primitives.serialization import load_pem_private_key

# Kalshi's documented production Trade API host.
BASE_URL = "https://external-api.kalshi.com"
CREDENTIALS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "kalshi_credentials.json")

# Paper-fill realism knobs. Kalshi's public market endpoint only ever exposes top-of-book
# yes/no bid & ask - no order-book depth ladder - so there is no way to simulate a paper fill
# against a *real* depth snapshot. These constants instead approximate "how thin is a KXBTC15M/
# KXBTC15M market usually" so a paper order behaves like a real one would: it can be too big
# for the book, and by the time a real order would land, the price has usually drifted a hair.
PAPER_LATENCY_TAX_DOLLARS = 0.01   # stands in for adverse price drift during a live order's network round-trip
PAPER_MIN_SIM_DEPTH = 8            # thinnest plausible top-of-book size on these markets
PAPER_MAX_SIM_DEPTH = 60           # thickest plausible top-of-book size on these markets
PAPER_NO_FILL_CHANCE = 0.03        # occasional fully-missed IOC, same as a live order can suffer

def _calibrated_now_et() -> datetime:
    """Returns timezone-aware datetime in America/New_York calibrated to exchange clock."""
    try:
        from backend.btc.kalshi_client import get_kalshi_utc_now
        return get_kalshi_utc_now().astimezone(ZoneInfo("America/New_York"))
    except Exception:
        return datetime.now(ZoneInfo("America/New_York"))

def _simulated_book_depth(ticker: str, side: str) -> int:
    """A deterministic-but-varying stand-in for real order-book depth, since Kalshi's market
    endpoint doesn't expose one. Deterministic per (ticker, side, current minute) so repeated
    calls within the same trading decision don't jitter, but different markets/minutes do.
    Occasionally returns 0 to model a fully-missed IOC fill, same risk a live order carries."""
    import hashlib
    bucket = int(time.time() // 60)
    h = hashlib.sha256(f"{ticker}|{side}|{bucket}".encode()).hexdigest()
    roll = int(h[:8], 16) / 0xFFFFFFFF
    if roll < PAPER_NO_FILL_CHANCE:
        return 0
    span = PAPER_MAX_SIM_DEPTH - PAPER_MIN_SIM_DEPTH
    return PAPER_MIN_SIM_DEPTH + int(((roll - PAPER_NO_FILL_CHANCE) / (1.0 - PAPER_NO_FILL_CHANCE)) * span)

# ── Real order book for paper fills (Fix D) ───────────────────────────────────────────
# Kalshi's public GET /markets/{ticker}/orderbook returns resting BIDS per side as
# [[price_dollars, qty], ...] sorted ascending (best bid last). Buying YES lifts NO bids
# (YES ask = 1 - NO bid) and vice versa; selling YES hits YES bids. Paper orders walk these
# levels exactly like a live IOC would, so size beyond the visible book is partially filled.
PAPER_BOOK_CACHE_SEC = 1.0
_paper_book_cache: Dict[str, Any] = {}
_paper_book_lock = threading.Lock()

_ORDERBOOK_SESSION = requests.Session()

def _fetch_order_book(ticker: str) -> Optional[Dict[str, list]]:
    """{'yes': [(price, qty) best-first], 'no': [...]} of resting bids, or None on any failure."""
    t = str(ticker or "").upper()
    if not t or "_SYNTH" in t:
        return None
    now = time.time()
    with _paper_book_lock:
        hit = _paper_book_cache.get(t)
        if hit and now - hit[0] < PAPER_BOOK_CACHE_SEC:
            return hit[1]
    try:
        from urllib.parse import quote
        r = _ORDERBOOK_SESSION.get(f"{BASE_URL}/trade-api/v2/markets/{quote(t, safe='')}/orderbook", timeout=2.0)
        if r.status_code != 200:
            return None
        ob = (r.json() or {}).get("orderbook_fp") or {}
        book = {}
        is_empty = True
        for side in ("yes", "no"):
            levels = []
            for p, q in (ob.get(f"{side}_dollars") or []):
                try:
                    p, q = float(p), float(q)
                except (TypeError, ValueError):
                    continue
                if 0.0 < p < 1.0 and q > 0:
                    levels.append((p, q))
                    is_empty = False
            levels.sort(key=lambda x: x[0], reverse=True)  # best bid first
            book[side] = levels
        if is_empty:
            return None
        with _paper_book_lock:
            _paper_book_cache[t] = (now, book)
        return book
    except Exception:
        return None

def _walk_book(levels, count: float, price_ok) -> tuple:
    """Fill up to `count` across (price, qty) levels in order while price_ok(price).
    Returns (filled_count, total_cost)."""
    filled, cost = 0.0, 0.0
    for price, qty in levels:
        if filled >= count or not price_ok(price):
            break
        take = min(qty, count - filled)
        filled += take
        cost += take * price
    return filled, cost

def paper_buy_from_book(ticker: str, side: str, count: int, limit_price: float):
    """Simulated IOC buy against the real book. Returns (filled_int, vwap) or None if no book."""
    book = _fetch_order_book(ticker)
    if not book:
        return None
    opp = "no" if side.lower() == "yes" else "yes"
    asks = [(round(1.0 - p, 4), q) for p, q in book.get(opp, [])]  # cheapest ask first
    filled, cost = _walk_book(asks, float(count), lambda px: px <= limit_price + 1e-9)
    filled_int = int(filled)
    if filled_int <= 0:
        return (0, 0.0)
    # recompute cost for the whole-contract quantity actually filled
    _, cost = _walk_book(asks, float(filled_int), lambda px: px <= limit_price + 1e-9)
    return (filled_int, cost / filled_int)

def evaluate_l2_slippage_gate(
    ticker: str,
    side: str,
    requested_count: int,
    expected_price: float,
    max_vwap_slippage: float = 0.025,
) -> Dict[str, Any]:
    """
    Walks the real L2 orderbook asks to compute the Volume-Weighted Average Fill Price (VWAP)
    for `requested_count` contracts and caps contract size so cumulative VWAP slippage never
    exceeds `max_vwap_slippage` above the reference ask price.
    """
    try:
        req_c = max(1, int(requested_count))
        exp_p = float(expected_price) if expected_price is not None else 0.50
    except (TypeError, ValueError):
        return {"allowed": True, "safe_count": requested_count, "vwap": expected_price, "slippage": 0.0, "book_available": False}

    book = _fetch_order_book(ticker)
    if not book:
        return {"allowed": True, "safe_count": req_c, "vwap": exp_p, "slippage": 0.0, "book_available": False}

    opp = "no" if str(side or "").lower().strip() == "yes" else "yes"
    asks = [(round(1.0 - p, 4), q) for p, q in book.get(opp, []) if q > 0]
    if not asks:
        return {"allowed": True, "safe_count": req_c, "vwap": exp_p, "slippage": 0.0, "book_available": False}

    top_ask = asks[0][0]
    # P0-8 fix: anchor max_vwap to expected_price (not max(exp_p, top_ask)) so ask jumps are detected
    ref_price = exp_p if (0.0 < exp_p < 1.0) else top_ask
    max_vwap = ref_price + max_vwap_slippage

    safe_filled = 0
    cum_cost = 0.0
    for px, qty in asks:
        avail_int = int(qty)
        for _ in range(avail_int):
            if safe_filled >= req_c:
                break
            next_cost = cum_cost + px
            next_vwap = next_cost / (safe_filled + 1)
            if next_vwap <= max_vwap + 1e-9:
                safe_filled += 1
                cum_cost = next_cost
            else:
                break
        if safe_filled >= req_c:
            break

    if safe_filled <= 0:
        return {
            "allowed": False,
            "safe_count": 0,
            "requested_count": req_c,
            "vwap": round(top_ask, 4),
            "top_ask": top_ask,
            "slippage": round(top_ask - exp_p, 4),
            "book_available": True,
        }

    vwap = round(cum_cost / safe_filled, 4)
    return {
        "allowed": True,
        "safe_count": safe_filled,
        "requested_count": req_c,
        "vwap": vwap,
        "top_ask": top_ask,
        "slippage": round(vwap - exp_p, 4),
        "book_available": True,
    }

def paper_sell_from_book(ticker: str, side: str, count: float, floor_price: float):
    """Simulated IOC sell of `side` contracts into the real bids. Returns (filled, vwap) or None."""
    book = _fetch_order_book(ticker)
    if not book:
        return None
    filled, cost = _walk_book(book.get(side.lower(), []), float(count), lambda px: px >= floor_price - 1e-9)
    if filled <= 0:
        return (0.0, 0.0)
    return (filled, cost / filled)

def paper_exit_price(ticker: str, side: str, count: float, best_bid: float, cushion: float = 0.03) -> float:
    """Realistic per-contract exit price for closing a whole paper position now.
    Walks the real bids down to `best_bid - cushion` (what a live reduce-only exit crosses);
    any size the book can't absorb there is priced at that floor (the worst a live retry
    accepts). Minus the same latency tax as entries. Falls back to best_bid - tax."""
    try:
        best_bid = float(best_bid)
        count = float(count)
    except (TypeError, ValueError):
        return 0.0
    if not (0.0 < best_bid < 1.0) or count <= 0:
        return round(max(0.0, best_bid), 4)
    floor = max(0.01, best_bid - cushion)
    px = best_bid
    res = paper_sell_from_book(ticker, side, count, floor)
    if res is not None and res[0] > 0:
        filled, vwap = res
        px = (filled * vwap + max(0.0, count - filled) * floor) / count
    return round(max(0.01, px - PAPER_LATENCY_TAX_DOLLARS), 4)

class KalshiTrader:
    def __init__(self, key_id: Optional[str] = None, private_key_pem: Optional[str] = None, fail_fast: bool = False):
        self._is_global_singleton = bool(key_id is None and private_key_pem is None)
        self.key_id = key_id or os.environ.get("KALSHI_KEY_ID")
        self.private_key_pem = private_key_pem or os.environ.get("KALSHI_PRIVATE_KEY")
        self.fail_fast = fail_fast
        self._private_key_obj = None
        self._order_submit_lock = threading.Lock()

        if not self.key_id or not self.private_key_pem:
            self._load_from_credentials_file()

        self._cached_balance = None
        self._cached_balance_time = 0.0
        self._cached_positions = None
        self._cached_positions_time = 0.0
        self._cached_markets = {}
        self._cached_market_times = {}
        self._lock = threading.Lock()

        self.session = requests.Session()
        adapter = requests.adapters.HTTPAdapter(pool_connections=20, pool_maxsize=50, max_retries=1)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)

        # Dedicated session for order-mutating endpoints (place_order, close_position)
        # with max_retries=0 to prevent duplicate fills on network timeouts.
        self.order_session = requests.Session()
        order_adapter = requests.adapters.HTTPAdapter(pool_connections=20, pool_maxsize=50, max_retries=0)
        self.order_session.mount("https://", order_adapter)
        self.order_session.mount("http://", order_adapter)

        if self.private_key_pem:
            try:
                self._private_key_obj = load_pem_private_key(self.private_key_pem.encode("utf-8"), password=None)
            except Exception as e:
                logger.error(f"[KalshiTrader] Error loading private key: {e}")

    def _load_from_credentials_file(self):
        if os.path.exists(CREDENTIALS_FILE):
            try:
                with open(CREDENTIALS_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self.key_id = data.get("key_id", self.key_id)
                    self.private_key_pem = data.get("private_key", self.private_key_pem)
            except Exception as e:
                logger.error(f"[KalshiTrader] Error reading credentials file: {e}")

    def is_authenticated(self) -> bool:
        return bool(self.key_id and self._private_key_obj)

    _clock_offset_sec: float = 0.0
    _clock_offset_ts: float = 0.0

    @classmethod
    def _get_calibrated_time_ms(cls) -> int:
        now = time.time()
        if now - cls._clock_offset_ts > 300.0:
            try:
                import email.utils
                r = requests.head(f"{BASE_URL}/trade-api/v2/exchange/status", timeout=2.0)
                if "Date" in r.headers:
                    srv_ts = email.utils.parsedate_to_datetime(r.headers["Date"]).timestamp()
                    cls._clock_offset_sec = (srv_ts + 0.4) - time.time()
                    cls._clock_offset_ts = time.time()
            except Exception:
                cls._clock_offset_ts = now - 240.0
        return int((time.time() + cls._clock_offset_sec) * 1000)

    def _sign_headers(self, method: str, path: str) -> Dict[str, str]:
        if not self.is_authenticated():
            raise ValueError("Kalshi API credentials not configured or private key invalid.")

        timestamp = str(self._get_calibrated_time_ms())
        msg_string = timestamp + method.upper() + path

        if isinstance(self._private_key_obj, ed25519.Ed25519PrivateKey):
            signature = self._private_key_obj.sign(msg_string.encode("utf-8"))
        else:
            signature = self._private_key_obj.sign(
                msg_string.encode("utf-8"),
                padding.PSS(
                    mgf=padding.MGF1(hashes.SHA256()),
                    salt_length=padding.PSS.MAX_LENGTH
                ),
                hashes.SHA256()
            )
        signature_b64 = base64.b64encode(signature).decode("utf-8")

        return {
            "KALSHI-ACCESS-KEY": self.key_id,
            "KALSHI-ACCESS-SIGNATURE": signature_b64,
            "KALSHI-ACCESS-TIMESTAMP": timestamp,
            "Content-Type": "application/json",
            "Accept": "application/json"
        }

    _GLOBAL_BALANCE_CACHE: Dict[str, tuple] = {}
    _GLOBAL_BALANCE_LOCK = threading.Lock()

    def get_balance(self, force_refresh: bool = False, fail_fast: Optional[bool] = None) -> Dict[str, Any]:
        """
        Retrieves live portfolio balance and dollar breakdown (cached for 12.0s process-wide per key_id).
        Protected with exponential backoff on HTTP 429 and network errors, or immediate fail-fast.
        """
        use_fail_fast = self.fail_fast if fail_fast is None else fail_fast
        now = time.time()
        key_cache_id = str(self.key_id or "__default__")
        with self._lock:
            if not force_refresh and self._cached_balance and (now - self._cached_balance_time < 12.0):
                return self._cached_balance
        if not force_refresh:
            with KalshiTrader._GLOBAL_BALANCE_LOCK:
                g_hit = KalshiTrader._GLOBAL_BALANCE_CACHE.get(key_cache_id)
                if g_hit and (now - g_hit[0] < 12.0):
                    with self._lock:
                        self._cached_balance = g_hit[1]
                        self._cached_balance_time = g_hit[0]
                    return g_hit[1]

        path = "/trade-api/v2/portfolio/balance"
        max_attempts = 1 if use_fail_fast else 3
        backoff = 1.0
        for attempt in range(1, max_attempts + 1):
            try:
                headers = self._sign_headers("GET", path)
                resp = self.session.get(f"{BASE_URL}{path}", headers=headers, timeout=5.0)
                if resp.status_code == 429 or resp.status_code in [502, 503, 504]:
                    if resp.status_code == 429:
                        stale_bal = self._cached_balance
                        if not stale_bal:
                            with KalshiTrader._GLOBAL_BALANCE_LOCK:
                                g_stale = KalshiTrader._GLOBAL_BALANCE_CACHE.get(key_cache_id)
                                if g_stale:
                                    stale_bal = g_stale[1]
                        if stale_bal:
                            logger.info("[KalshiTrader] HTTP 429 received from Kalshi; returning stale cached balance cleanly.")
                            return stale_bal
                        if use_fail_fast:
                            logger.warning("[KalshiTrader] get_balance received HTTP 429 (fail_fast=True). Failing fast without sleep.")
                            return {
                                "success": False,
                                "error": f"Kalshi 429 rate limit exceeded: {resp.text}",
                                "status_code": 429,
                                "balance_dollars": 0.0,
                                "balance_cents": 0
                            }
                    if attempt < max_attempts:
                        logger.warning(
                            f"[KalshiTrader] get_balance received HTTP {resp.status_code}, "
                            f"retrying in {backoff:.1f}s (attempt {attempt}/{max_attempts})..."
                        )
                        time.sleep(backoff)
                        backoff *= 2.0
                        continue
                if resp.status_code == 200:
                    data = resp.json()
                    dollars = float(data.get("balance_dollars", int(data.get("balance", 0)) / 100.0))
                    cents = int(data.get("balance", 0))
                    # Kalshi returns portfolio_value in cents
                    port_val = float(data.get("portfolio_value", 0.0)) / 100.0
                    res = {
                        "success": True,
                        "balance_dollars": dollars,
                        "balance_cents": cents,
                        "portfolio_value": port_val,
                        "updated_ts": data.get("updated_ts"),
                        "raw": data
                    }
                    with self._lock:
                        self._cached_balance = res
                        self._cached_balance_time = now
                    with KalshiTrader._GLOBAL_BALANCE_LOCK:
                        KalshiTrader._GLOBAL_BALANCE_CACHE[key_cache_id] = (now, res)
                    return res
                return {
                    "success": False,
                    "error": f"HTTP {resp.status_code}: {resp.text}",
                    "balance_dollars": 0.0,
                    "balance_cents": 0
                }
            except (requests.exceptions.RequestException, requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
                if use_fail_fast:
                    logger.warning(f"[KalshiTrader] get_balance network error ({e}) with fail_fast=True. Failing fast without sleep.")
                    return {
                        "success": False,
                        "error": str(e),
                        "balance_dollars": 0.0,
                        "balance_cents": 0
                    }
                if attempt < max_attempts:
                    logger.warning(
                        f"[KalshiTrader] get_balance network error ({e}), "
                        f"retrying in {backoff:.1f}s (attempt {attempt}/{max_attempts})..."
                    )
                    time.sleep(backoff)
                    backoff *= 2.0
                    continue
                return {
                    "success": False,
                    "error": str(e),
                    "balance_dollars": 0.0,
                    "balance_cents": 0
                }
            except Exception as e:
                return {
                    "success": False,
                    "error": str(e),
                    "balance_dollars": 0.0,
                    "balance_cents": 0
                }

    def get_exchange_breakdown(self, force_refresh: bool = False) -> Dict[str, Any]:
        """
        Retrieves per-exchange shard balance breakdown (e.g. Exchange 0 vs Exchange 2).
        """
        bal_res = self.get_balance(force_refresh=force_refresh)
        if not bal_res.get("success"):
            return {
                "success": False,
                "error": bal_res.get("error", "Failed to fetch balance"),
                "total_balance": 0.0,
                "exchanges": []
            }

        raw = bal_res.get("raw", {})
        breakdown = raw.get("balance_breakdown", [])

        exchange_names = {
            0: "Exchange 0 (Main / Cash)",
            1: "Exchange 1 (Rates / Yields)",
            2: "Exchange 2 (Crypto 15M & Commodities)",
            3: "Exchange 3 (Specialty & Sports)"
        }
        found_map = {}
        for b_item in breakdown:
            idx = b_item.get("exchange_index")
            try:
                bal = float(b_item.get("balance", 0.0))
            except (ValueError, TypeError):
                bal = 0.0
            if idx is not None:
                found_map[idx] = bal

        exchanges = []
        for idx in [0, 1, 2, 3]:
            bal = found_map.get(idx, 0.0)
            exchanges.append({
                "exchange_index": idx,
                "name": exchange_names.get(idx, f"Exchange {idx}"),
                "balance": round(bal, 4)
            })

        return {
            "success": True,
            "total_balance": bal_res.get("balance_dollars", 0.0),
            "portfolio_value": bal_res.get("portfolio_value", 0.0),
            "exchanges": exchanges
        }

    def transfer_between_exchanges(
        self,
        source_exchange: int = 0,
        destination_exchange: int = 2,
        amount_dollars: float = 0.0
    ) -> Dict[str, Any]:
        """
        Transfers funds between Kalshi exchange matching engine shards 
        (e.g., Shard 0 main balance to Shard 2 crypto trading engine).
        Amount is converted to centicents (1 dollar = 10,000 centicents).
        """
        try:
            amt = round(float(amount_dollars), 4)
            if amt <= 0:
                return {"success": False, "error": "Transfer amount must be greater than $0.00."}
        except (ValueError, TypeError):
            return {"success": False, "error": "Invalid transfer amount."}

        # Verify source exchange balance
        bal_res = self.get_exchange_breakdown(force_refresh=True)
        if not bal_res.get("success"):
            return {"success": False, "error": bal_res.get("error", "Could not verify exchange balances before transfer.")}

        source_bal = 0.0
        for ex in bal_res.get("exchanges", []):
            if ex.get("exchange_index") == source_exchange:
                source_bal = float(ex.get("balance", 0.0))
                break

        if source_bal < amt:
            return {
                "success": False,
                "error": f"Insufficient funds in Exchange {source_exchange}: ${source_bal:.2f} available, but requested ${amt:.2f}."
            }

        amount_centicents = int(round(amt * 10000))
        path = "/trade-api/v2/portfolio/intra_exchange_instance_transfer"
        payload = {
            "source": "event_contract",
            "destination": "event_contract",
            "source_exchange_shard": int(source_exchange),
            "destination_exchange_shard": int(destination_exchange),
            "amount": amount_centicents
        }

        try:
            headers = self._sign_headers("POST", path)
            resp = self.session.post(f"{BASE_URL}{path}", json=payload, headers=headers, timeout=10.0)
            if resp.status_code != 200:
                err_msg = resp.text
                try:
                    err_json = resp.json()
                    err_msg = err_json.get("error", {}).get("message", err_msg)
                except Exception as e:
                    logger.debug(f"Ignored exception: {e}")
                return {"success": False, "error": f"Kalshi transfer rejected (HTTP {resp.status_code}): {err_msg}"}

            data = resp.json()
            transfer_id = data.get("transfer_id", str(uuid.uuid4()))

            # Invalidate balance cache so fresh balances are immediately reported
            with self._lock:
                self._cached_balance = None
                self._cached_balance_time = 0.0
            with KalshiTrader._GLOBAL_BALANCE_LOCK:
                KalshiTrader._GLOBAL_BALANCE_CACHE.pop(str(self.key_id or "__default__"), None)

            fresh_res = self.get_exchange_breakdown(force_refresh=True)
            logger.info(f"[KalshiTrader] Transferred ${amt:.2f} from Exchange {source_exchange} to Exchange {destination_exchange} (Transfer ID: {transfer_id})")

            return {
                "success": True,
                "transfer_id": transfer_id,
                "amount_dollars": amt,
                "source_exchange": source_exchange,
                "destination_exchange": destination_exchange,
                "exchanges": fresh_res.get("exchanges", [])
            }
        except Exception as e:
            logger.error(f"[KalshiTrader] Transfer exception: {e}")
            return {"success": False, "error": f"Transfer failed: {str(e)}"}

    def _sweep_to_target_exchange(
        self,
        breakdown: list,
        target_ex: int,
        needed: float,
        shard_bal: float,
    ) -> float:
        """
        Sweeps deficit from eligible non-target shards into `target_ex` without touching
        Exchange 2 (Crypto 15M). Prioritizes Exchange 3 (Sports) then Exchange 0 (Main).
        """
        if needed <= 0 or int(target_ex) == 2:
            return round(shard_bal, 4)

        priority = {3: 0, 0: 1}
        ordered = sorted(
            breakdown or [],
            key=lambda b: (priority.get(int(b.get("exchange_index", 0)), 2), -float(b.get("balance", 0.0))),
        )
        deficit = round(float(needed), 4)
        cur_bal = float(shard_bal)
        for b_item in ordered:
            if deficit < 0.01:
                break
            try:
                b_idx = int(b_item.get("exchange_index", 0))
                b_val = float(b_item.get("balance", 0.0))
            except (ValueError, TypeError):
                continue
            # Never sweep from Crypto Shard 2 into non-crypto shards
            if b_idx in (int(target_ex), 2) or b_val < 0.01:
                continue
            avail_cents = math.floor(b_val * 100.0 + 1e-9) / 100.0
            sweep_amt = min(round(deficit, 2), avail_cents)
            if sweep_amt >= 0.01:
                logger.info(f"[KalshiTrader] Sweeping ${sweep_amt:.2f} from Exchange {b_idx} to Exchange {target_ex}...")
                tr_res = self.transfer_between_exchanges(b_idx, target_ex, sweep_amt)
                if isinstance(tr_res, dict) and tr_res.get("success"):
                    deficit = round(deficit - sweep_amt, 4)
                    cur_bal = round(cur_bal + sweep_amt, 4)
        return cur_bal

    def get_active_15m_market(
        self,
        series_ticker: str = "KXBTC15M",
        allow_synthetic: bool = True,
        force_refresh: bool = False,
        min_seconds_left: int = 45,
        require_window_open: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """
        Finds the active KXBTC15M market (cached for 2.5s for ultra-low latency real-time feeds).
        """
        def _parse_price(m_obj, dollar_key: str, raw_key: str) -> float:
            """P0-7 fix: prioritize *_dollars; always divide raw integer/whole-number cents by 100."""
            vd = m_obj.get(dollar_key)
            if vd is not None and str(vd).strip() != "":
                try:
                    return float(vd)
                except (ValueError, TypeError):
                    pass
            vr = m_obj.get(raw_key)
            if vr is not None and str(vr).strip() != "":
                try:
                    if isinstance(vr, int) and not isinstance(vr, bool):
                        return round(vr / 100.0, 4)
                    if isinstance(vr, str) and "." not in vr.strip():
                        return round(int(vr.strip()) / 100.0, 4)
                    f = float(vr)
                    return round(f / 100.0, 4) if f > 1.0 else f
                except (ValueError, TypeError):
                    pass
            return 0.0

        def _apply_ws_overlay(m_dict: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
            """P0-14 fix: overlay 0ms WS quotes on BOTH cache hits and misses, deriving NO from YES."""
            if not isinstance(m_dict, dict) or m_dict.get("is_synthetic"):
                return m_dict
            tk = m_dict.get("ticker") or m_dict.get("event_ticker")
            if not tk:
                return m_dict
            try:
                from backend.btc.kalshi_ws import get_market_cache, subscribe_to_market
                subscribe_to_market(tk)
                ws_q = get_market_cache(tk)
                if ws_q and isinstance(ws_q, dict):
                    ws_yb = _parse_price(ws_q, "yes_bid_dollars", "yes_bid")
                    ws_ya = _parse_price(ws_q, "yes_ask_dollars", "yes_ask")
                    ws_nb = _parse_price(ws_q, "no_bid_dollars", "no_bid")
                    ws_na = _parse_price(ws_q, "no_ask_dollars", "no_ask")
                    ws_lp = _parse_price(ws_q, "price_dollars", "last_price")
                    if ws_yb > 0.0 or ws_ya > 0.0:
                        out = dict(m_dict)
                        if ws_yb > 0.0:
                            out["yes_bid"] = ws_yb
                            if ws_na <= 0.0:
                                ws_na = round(1.0 - ws_yb, 4)
                        if ws_ya > 0.0:
                            out["yes_ask"] = ws_ya
                            if ws_nb <= 0.0:
                                ws_nb = round(1.0 - ws_ya, 4)
                        if ws_nb > 0.0:
                            out["no_bid"] = ws_nb
                        if ws_na > 0.0:
                            out["no_ask"] = ws_na
                        if ws_lp > 0.0:
                            out["last_price"] = ws_lp
                        return out
            except Exception:
                pass
            return m_dict

        now_ts = time.time()
        with self._lock:
            if not force_refresh and self._cached_markets.get(series_ticker) and (now_ts - self._cached_market_times.get(series_ticker, 0.0) < 2.5):
                # Synthetic contracts are useful only for paper trading. Never
                # surface one to the live-order path from the short-lived cache.
                if allow_synthetic or not self._cached_markets[series_ticker].get("is_synthetic"):
                    cached_close = self._cached_markets[series_ticker].get("close_time")
                    if cached_close and min_seconds_left > 0:
                        try:
                            ct = datetime.fromisoformat(cached_close.replace("Z", "+00:00"))
                            try:
                                from backend.btc.kalshi_client import get_kalshi_utc_now
                                _now_u = get_kalshi_utc_now()
                            except Exception:
                                _now_u = datetime.now(timezone.utc)
                            _sec_left = (ct - _now_u).total_seconds()
                            if _sec_left > min_seconds_left:
                                if not require_window_open or _sec_left <= 902.0:
                                    return _apply_ws_overlay(self._cached_markets.get(series_ticker))
                        except Exception:
                            if not require_window_open:
                                return _apply_ws_overlay(self._cached_markets.get(series_ticker))
                    else:
                        if not require_window_open:
                            return _apply_ws_overlay(self._cached_markets.get(series_ticker))

        markets = []
        try:
            # 1. Primary: query /trade-api/v2/events with nested markets.
            # Active 15M crypto contracts are indexed under events; querying /markets directly
            # with series_ticker misses active contracts because series_ticker is unpopulated on them.
            ev_path = "/trade-api/v2/events"
            headers = self._sign_headers('GET', ev_path)
            ev_resp = self.session.get(
                f"{BASE_URL}{ev_path}",
                params={"series_ticker": series_ticker, "with_nested_markets": "true"},
                headers=headers,
                timeout=5.0,
            )
            if ev_resp.status_code == 200:
                events = ev_resp.json().get("events", [])
                for ev in events:
                    for m in ev.get("markets", []):
                        markets.append(m)
        except Exception as _ev_err:
            logger.debug(f"[KalshiTrader] Error fetching nested event markets: {_ev_err}")

        # 2. Fallback: query /trade-api/v2/markets directly
        if not markets:
            path = "/trade-api/v2/markets"
            try:
                headers = self._sign_headers('GET', path)
                resp = self.session.get(
                    f"{BASE_URL}{path}",
                    params={"series_ticker": series_ticker, "limit": 100},
                    headers=headers,
                    timeout=5.0,
                )
                if resp.status_code == 200:
                    markets = resp.json().get("markets", [])
            except Exception as e:
                logger.error(f"[KalshiTrader] Direct market query error: {e}")

        try:
            try:
                from backend.btc.kalshi_client import get_kalshi_utc_now
                now_utc = get_kalshi_utc_now()
            except Exception:
                now_utc = datetime.now(timezone.utc)
            valid = []
            for m in markets:
                ct_str = m.get("close_time")
                if ct_str:
                    try:
                        ct = datetime.fromisoformat(ct_str.replace("Z", "+00:00"))
                        seconds_left = (ct - now_utc).total_seconds()
                        if (min_seconds_left <= 0 or seconds_left > min_seconds_left) and m.get("status") in ["active", "open"]:
                            if require_window_open and seconds_left > 902.0:
                                continue
                            valid.append((ct, m))
                    except Exception as e:
                        logger.debug(f"Quote parse error: {e}")
            if valid:
                spot_price = 0.0
                raw_asset = series_ticker.replace("KX", "").replace("15M", "")
                try:
                    from backend.engine.multi_asset_fetcher import get_asset_ticker
                    spot_price = float(get_asset_ticker(raw_asset).get("price", 0.0) or 0.0)
                except Exception:
                    pass
                if spot_price <= 0.0:
                    try:
                        from backend.btc.data_fetcher import get_live_15m_target_data
                        spot_price = float(get_live_15m_target_data(raw_asset).get("target_price", 0.0) or 0.0)
                    except Exception:
                        pass

                def _extract_strike(m_obj):
                    for k in ("strike_price", "floor_strike", "cap_strike", "strike", "target_price", "custom_strike"):
                        v = m_obj.get(k)
                        if v is not None:
                            try:
                                val = float(v)
                                if val > 0:
                                    if spot_price > 0 and (val < 0.2 * spot_price or val > 5.0 * spot_price):
                                        continue
                                    return val
                            except (ValueError, TypeError):
                                pass
                    tk = str(m_obj.get("ticker") or "")
                    is_15m = "15M" in str(series_ticker).upper() or "15M" in tk.upper()
                    if "-" in tk and not is_15m:
                        lp = tk.split("-")[-1].lstrip("T").lstrip("B")
                        if lp not in ("00", "15", "30", "45"):
                            try:
                                val = float(lp)
                                if spot_price > 0 and (val < 0.2 * spot_price or val > 5.0 * spot_price):
                                    pass
                                elif val > 0:
                                    return val
                            except ValueError:
                                pass
                    return spot_price if spot_price > 0 else 0.0

                valid.sort(key=lambda x: (x[0], abs(_extract_strike(x[1]) - spot_price) if spot_price > 0 else 0.0))
                ct, active_m = valid[0]

                yes_bid = _parse_price(active_m, "yes_bid_dollars", "yes_bid")
                yes_ask = _parse_price(active_m, "yes_ask_dollars", "yes_ask")
                no_bid  = _parse_price(active_m, "no_bid_dollars", "no_bid")
                no_ask  = _parse_price(active_m, "no_ask_dollars", "no_ask")
                last_price = _parse_price(active_m, "last_price_dollars", "last_price")
                if yes_bid > 0.0 and (no_ask <= 0.0 or no_ask >= 1.0):
                    no_ask = round(1.0 - yes_bid, 4)
                if yes_ask > 0.0 and (no_bid <= 0.0 or no_bid >= 1.0):
                    no_bid = round(1.0 - yes_ask, 4)

                # If the authenticated API returned all zeros, fallback to public client
                if yes_bid == 0.0 and yes_ask == 0.0:
                    try:
                        from backend.btc.kalshi_client import \
                            get_kalshi_15m_market
                        # BUG-01 fix (audit ref: pub = get_kalshi_15m_market())
                        pub = get_kalshi_15m_market(series_ticker=series_ticker)
                        if pub:
                            yes_bid    = float(pub.get("yes_bid")  or yes_bid)
                            yes_ask    = float(pub.get("yes_ask")  or yes_ask)
                            no_bid     = float(pub.get("no_bid")   or no_bid)
                            no_ask     = float(pub.get("no_ask")   or no_ask)
                            last_price = float(pub.get("last_price") or pub.get("yes_bid") or last_price)
                    except Exception as e:
                        logger.debug(f"Quote parse error: {e}")

                # Overlay ultra-fresh quotes from Kalshi WebSocket cache if available (0 ms)
                m_ticker = active_m.get("ticker") or active_m.get("event_ticker")
                if m_ticker:
                    try:
                        from backend.btc.kalshi_ws import get_market_cache, subscribe_to_market
                        subscribe_to_market(m_ticker)
                        ws_q = get_market_cache(m_ticker)
                        if ws_q:
                            ws_yb = _parse_price(ws_q, "yes_bid_dollars", "yes_bid")
                            ws_ya = _parse_price(ws_q, "yes_ask_dollars", "yes_ask")
                            ws_nb = _parse_price(ws_q, "no_bid_dollars", "no_bid")
                            ws_na = _parse_price(ws_q, "no_ask_dollars", "no_ask")
                            ws_lp = _parse_price(ws_q, "price_dollars", "last_price")
                            if ws_yb > 0.0 or ws_ya > 0.0:
                                if ws_yb > 0.0:
                                    yes_bid = ws_yb
                                    if ws_na <= 0.0:
                                        ws_na = round(1.0 - ws_yb, 4)
                                if ws_ya > 0.0:
                                    yes_ask = ws_ya
                                    if ws_nb <= 0.0:
                                        ws_nb = round(1.0 - ws_ya, 4)
                                no_bid  = ws_nb or no_bid
                                no_ask  = ws_na or no_ask
                                last_price = ws_lp or last_price
                    except Exception:
                        pass

                strike_val = _extract_strike(active_m)
                if (strike_val <= 0.0 or (spot_price > 0 and (strike_val < 0.2 * spot_price or strike_val > 5.0 * spot_price))) and spot_price > 0.0:
                    strike_val = spot_price

                res_market = {
                    "ticker": active_m.get("ticker") or active_m.get("event_ticker"),
                    "event_ticker": active_m.get("event_ticker", ""),
                    "title": active_m.get("title", ""),
                    "strike_price": float(strike_val or 0.0),
                    "close_time": active_m.get("close_time", ""),
                    "yes_bid": yes_bid,
                    "yes_ask": yes_ask,
                    "no_bid": no_bid,
                    "no_ask": no_ask,
                    "last_price": last_price,
                    "volume_24h": float(active_m.get("volume_24h_fp") or 0.0),
                    "status": active_m.get("status", "open"),
                    "exchange_index": active_m.get("exchange_index"),
                    "is_synthetic": False,
                }
                with self._lock:
                    self._cached_markets[series_ticker] = res_market
                    self._cached_market_times[series_ticker] = now_ts
                return res_market
        except Exception as e:
            logger.error(f"[KalshiTrader] Error getting active 15M market: {e}")
        # Synthetic fallback if allowed — enrich with public client data for live P&L
        # Only fallback to synthetic if Kalshi returned no real markets (e.g. test or GOLD).
        # If real markets exist on Kalshi but their window has not opened yet, return None rather than fabricating a synthetic market.
        if allow_synthetic and not markets:
            pub_yes_bid, pub_yes_ask, pub_no_bid, pub_no_ask = 0.0, 0.0, 0.0, 0.0
            pub_strike = 0.0
            try:
                from backend.btc.kalshi_client import get_kalshi_15m_market
                from backend.engine.multi_asset_fetcher import get_asset_ticker
                pub = get_kalshi_15m_market(series_ticker=series_ticker)
                if pub:
                    pub_yes_bid = float(pub.get("yes_bid") or 0.0)
                    pub_yes_ask = float(pub.get("yes_ask") or 0.0)
                    pub_no_bid  = float(pub.get("no_bid")  or 0.0)
                    pub_no_ask  = float(pub.get("no_ask")  or 0.0)
                    pub_strike  = float(pub.get("target_price") or pub.get("strike") or pub.get("floor_strike") or 0.0)

                if pub_strike <= 0.0:
                    pub_strike = float(get_asset_ticker(series_ticker.replace("KX", "").replace("15M", "")).get("price", 0.0))
            except Exception as e:
                logger.debug(f"Ignored exception: {e}")
            return {
                "ticker": f"{series_ticker}_SYNTH",
                "title": f"Synthetic {series_ticker} 15M",
                "strike_price": pub_strike,
                "close_time": "",
                "yes_bid": pub_yes_bid,
                "yes_ask": pub_yes_ask,
                "no_bid": pub_no_bid,
                "no_ask": pub_no_ask,
                "last_price": pub_yes_bid,
                "volume_24h": 0.0,
                "status": "synthetic",
                "is_synthetic": True,
            }
        return None

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.5, min=1, max=5),
        retry=retry_if_exception_type((requests.exceptions.RequestException, requests.exceptions.Timeout, requests.exceptions.ConnectionError)),
        retry_error_callback=lambda retry_state: {
            "success": False,
            "result": "",
            "error": f"Kalshi API retries exhausted: {retry_state.outcome.exception()}",
        }
    )
    def get_market_result(self, ticker: str, fail_fast: bool = False, timeout_sec: float = 2.0) -> Dict[str, Any]:
        """Return Kalshi's official result for one exact market ticker."""
        clean_ticker = str(ticker or "").strip()
        if not clean_ticker or clean_ticker.endswith("_SYNTH"):
            return {"success": False, "result": "", "error": "No official Kalshi ticker available."}

        # Fast-Path 0: In-memory market results cache
        try:
            from backend.btc.market_results import _load
            cached_mr = _load().get(clean_ticker)
            if cached_mr in ("YES", "NO"):
                return {"success": True, "result": cached_mr.lower(), "status": "finalized"}
        except Exception:
            pass

        # Check in-memory market cache first for instant sub-millisecond status/result
        try:
            import sys
            if "backend.engine.kalshi_market_cache" in sys.modules:
                kmc_cls = sys.modules["backend.engine.kalshi_market_cache"].KalshiMarketCache
                if kmc_cls._instance:
                    cached_m = kmc_cls._instance.get_market(clean_ticker)
                    if cached_m and cached_m.get("status") in ("determined", "settled", "finalized"):
                        res = str(cached_m.get("result") or "").strip().lower()
                        return {
                            "success": True,
                            "result": res if res in {"yes", "no"} else "",
                            "status": str(cached_m.get("status") or "").lower(),
                            "market": cached_m,
                        }
        except Exception:
            pass

        is_fail_fast = fail_fast or getattr(self, "fail_fast", False)
        path = f"/trade-api/v2/markets/{quote(clean_ticker, safe='')}"
        req_timeout = timeout_sec if is_fail_fast else 5.0
        try:
            req_headers = {"Accept": "application/json", "User-Agent": "ApexProps-Trader/1.0"}
            if self.is_authenticated():
                try:
                    req_headers = self._sign_headers("GET", path)
                except Exception:
                    pass
            resp = self.session.get(
                f"{BASE_URL}{path}",
                headers=req_headers,
                timeout=req_timeout,
            )
            if resp.status_code == 429 or resp.status_code in [502, 503, 504]:
                if is_fail_fast:
                    logger.warning(f"[KalshiTrader] get_market_result {ticker} HTTP {resp.status_code} with fail_fast=True. Returning immediately.")
                    return {"success": False, "result": "", "error": f"HTTP {resp.status_code}: {resp.text}"}
                logger.warning(f"[KalshiTrader] get_market_result {ticker} received HTTP {resp.status_code}, retrying with backoff...")
                raise requests.exceptions.RequestException(f"HTTP {resp.status_code} Rate Limit / Server Error: {resp.text}")

            if resp.status_code != 200:
                return {
                    "success": False,
                    "result": "",
                    "error": f"HTTP {resp.status_code}: {resp.text}",
                }
            market = resp.json().get("market", {})
            result = str(market.get("result") or "").strip().lower()
            return {
                "success": True,
                "result": result if result in {"yes", "no"} else "",
                "status": str(market.get("status") or "").lower(),
                "market": market,
            }
        except requests.exceptions.RequestException as e:
            if is_fail_fast:
                return {"success": False, "result": "", "error": str(e)}
            raise
        except Exception as e:
            return {"success": False, "result": "", "error": str(e)}

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.5, min=1, max=5),
        retry=retry_if_exception_type((requests.exceptions.RequestException, requests.exceptions.Timeout, requests.exceptions.ConnectionError)),
        retry_error_callback=lambda retry_state: {
            "success": False,
            "error": f"Kalshi API retries exhausted: {retry_state.outcome.exception()}",
        }
    )
    def get_market_quote(self, ticker: str) -> Dict[str, Any]:
        """Return executable YES/NO bid prices for one exact open market."""
        clean_ticker = str(ticker or "").strip()
        if not clean_ticker or clean_ticker.endswith("_SYNTH"):
            return {"success": False, "error": "No official Kalshi ticker available."}

        def as_dollars(market: Dict[str, Any], field: str) -> float:
            value = market.get(f"{field}_dollars")
            if value is None:
                value = market.get(field)
            try:
                price = float(value)
                return round(price / 100.0, 4) if price > 1.0 else round(price, 4)
            except (TypeError, ValueError):
                return 0.0

        # --- WebSocket Fast Path ---
        try:
            from backend.btc.kalshi_ws import get_market_cache, subscribe_to_market
            subscribe_to_market(clean_ticker)
            cached = get_market_cache(clean_ticker)
            if cached:
                # The WS data sends values in cents usually, scale to dollars.
                ws_yes_bid = as_dollars(cached, "yes_bid")
                ws_yes_ask = as_dollars(cached, "yes_ask")
                ws_no_bid = as_dollars(cached, "no_bid")
                ws_no_ask = as_dollars(cached, "no_ask")
                # Kalshi's WS "ticker" channel only carries yes_bid/yes_ask. Reading no_bid
                # straight from it returned 0.00 for every market, which made the settler treat
                # every NO stop-loss as an "empty book" and hold NO losers to a $0 settlement.
                # Derive the NO side from the YES side (no_bid = 1 - yes_ask, no_ask = 1 - yes_bid).
                if ws_no_bid <= 0.0 and 0.0 < ws_yes_ask < 1.0:
                    ws_no_bid = round(1.0 - ws_yes_ask, 4)
                if ws_no_ask <= 0.0 and 0.0 < ws_yes_bid < 1.0:
                    ws_no_ask = round(1.0 - ws_yes_bid, 4)
                if ws_yes_bid > 0.0 or ws_yes_ask > 0.0 or ws_no_bid > 0.0:
                    return {
                        "success": True,
                        "ticker": clean_ticker,
                        "yes_bid": ws_yes_bid,
                        "yes_ask": ws_yes_ask,
                        "no_bid": ws_no_bid,
                        "no_ask": ws_no_ask,
                        "price": as_dollars(cached, "price"),
                        "status": cached.get("status", "active"),
                        "source": "ws",
                    }
                # A WS message without any quote fields falls through to REST.
        except ImportError:
            pass
        # --- Fallback to REST ---

        path = f"/trade-api/v2/markets/{quote(clean_ticker, safe='')}"
        try:
            headers = {"Accept": "application/json", "User-Agent": "ApexProps-Trader/1.0"}
            if self.is_authenticated():
                try:
                    headers = self._sign_headers("GET", path)
                except Exception:
                    pass
            resp = self.session.get(
                f"{BASE_URL}{path}",
                headers=headers,
                timeout=5.0,
            )
            if resp.status_code == 429 or resp.status_code in [502, 503, 504]:
                logger.warning(f"[KalshiTrader] get_market_quote {ticker} received HTTP {resp.status_code}, retrying with backoff...")
                raise requests.exceptions.RequestException(f"HTTP {resp.status_code} Rate Limit / Server Error: {resp.text}")
            if resp.status_code != 200:
                return {"success": False, "error": f"HTTP {resp.status_code}: {resp.text}"}
            market = resp.json().get("market", {})
            status = str(market.get("status") or "").lower()
            if status not in {"active", "open"}:
                return {"success": False, "error": f"Market is not open (status: {status or 'unknown'})."}
            return {
                "success": True,
                "ticker": clean_ticker,
                "yes_bid": as_dollars(market, "yes_bid"),
                "no_bid": as_dollars(market, "no_bid"),
                "yes_ask": as_dollars(market, "yes_ask"),
                "no_ask": as_dollars(market, "no_ask"),
                "last_price": as_dollars(market, "last_price"),
                "exchange_index": market.get("exchange_index"),
                "market": market,
                "status": status,
            }
        except requests.exceptions.RequestException:
            raise
        except Exception as e:
            return {"success": False, "error": str(e)}

    def close_position(
        self,
        ticker: str,
        purchased_side: str,
        count: float,
        dry_run: bool = True,
        estimated_exit_price: Optional[float] = None,
        slippage_cushion: float = 0.01,
        fast_manual: bool = False,
    ) -> Dict[str, Any]:
        """Exit an existing YES/NO position at its current executable bid.

        ``slippage_cushion`` is how far past the bid the IOC limit may cross (live only).
        Stop-loss callers widen it on repeated no-fill attempts so a falling, thin book
        can't keep the position open all the way to a $0 settlement.

        Event-market V2 orders are quoted on the YES price scale.  Reducing a
        YES position means submitting an ask at the YES bid; reducing a NO
        position means submitting a bid at ``1 - no_bid``.  ``reduce_only``
        prevents this endpoint from opening an opposite position on a stale or
        partially closed trade.
        """
        side = str(purchased_side or "").upper().strip()
        if side not in {"YES", "NO"}:
            return {"success": False, "error": "Position side must be YES or NO."}
        try:
            requested_count = float(count)
        except (TypeError, ValueError):
            return {"success": False, "error": "Position count is invalid."}
        if requested_count <= 0:
            return {"success": False, "error": "Position count must be positive."}

        exit_price = 0.0
        quote_data: Dict[str, Any] = {"success": False}
        if fast_manual and estimated_exit_price is not None and 0.0 < float(estimated_exit_price) < 1.0:
            exit_price = float(estimated_exit_price)
            quote_data = {"success": True, "ticker": ticker, "source": "ws_cache_fast_manual"}
        else:
            quote_data = self.get_market_quote(ticker)
            if quote_data.get("success"):
                raw_exit_price = quote_data.get("yes_bid") if side == "YES" else quote_data.get("no_bid")
                try:
                    exit_price = float(raw_exit_price or 0.0)
                except (TypeError, ValueError):
                    exit_price = 0.0

        if dry_run:
            source = "kalshi_public_bid" if quote_data.get("success") else "simulated_dynamic_quote"
            if not (0.0 < exit_price < 1.0):
                if estimated_exit_price is not None and 0.0 < estimated_exit_price < 1.0:
                    exit_price = float(estimated_exit_price)
                else:
                    exit_price = 0.50
            # Same small latency tax as the entry side, and rounded to whole cents - a real bid
            # can never be crossed at a fractional-cent price the way the synthetic fallback quote
            # above can produce.
            from backend.btc.fees import kalshi_order_fee
            best_bid = exit_price
            exit_price = round(max(0.01, exit_price - PAPER_LATENCY_TAX_DOLLARS), 2)

            sim_depth = _simulated_book_depth(ticker, f"exit_{side}")
            filled_count = min(requested_count, sim_depth) if sim_depth > 0 else requested_count

            # Fix D: sell into Kalshi's real resting bids, down to the same 3c cushion a live
            # reduce-only exit crosses (see book_price below). Partial fills leave the rest open
            # for the next check cycle, exactly like a live exit.
            if 0.0 < best_bid < 1.0:
                book_fill = paper_sell_from_book(ticker, side, requested_count, max(0.01, best_bid - 0.03))
                if book_fill is not None and book_fill[0] > 0:
                    filled_count = round(book_fill[0], 4)
                    exit_price = round(max(0.01, book_fill[1] - PAPER_LATENCY_TAX_DOLLARS), 4)
                    source = "kalshi_order_book"
                    sim_depth = None
            # A missed exit isn't modeled as "stuck open forever" (unlike a missed entry, which
            # simply never happened) - a real stop/take-profit exit that fails to fill immediately
            # gets retried on the next check cycle, same as the live retry-with-fresh-quote path
            # above, so we fall back to a full fill here rather than blocking the exit outright.
            if filled_count <= 0:
                filled_count = requested_count

            fee_paid = round(kalshi_order_fee(exit_price, filled_count), 4)
            return {
                "success": True,
                "mode": "PAPER",
                "filled_count": filled_count,
                "remaining_count": max(0.0, round(requested_count - filled_count, 4)),
                "exit_price": exit_price,
                "fee_paid": fee_paid,
                "simulated_depth": sim_depth,
                "source": source,
            }

        if getattr(self, "_is_global_singleton", False):
            logger.error("[SAFEGUARD BLOCKED] Prevented close_position on unauthenticated global KalshiTrader singleton.")
            return {
                "success": False,
                "status": "blocked",
                "error": "CRITICAL SAFEGUARD: Close position on global KalshiTrader singleton is permanently disabled."
            }

        if not self.is_authenticated():
            return {"success": False, "error": "Kalshi credentials are not configured."}

        pre_positions = []
        if not fast_manual:
            try:
                pre_res = self.get_positions()
                if pre_res.get("success"):
                    pre_positions = pre_res.get("positions", [])
            except Exception as pre_err:
                logger.warning(f"[KalshiTrader] Failed to snapshot pre-close positions: {pre_err}")

        # Self-healing: if Kalshi reports the position is already flat (0.00), return success
        matching_pos = [p for p in pre_positions if p.get("ticker") == ticker]
        if matching_pos:
            actual_side_qty = self._extract_side_position(matching_pos[0], side)
            if actual_side_qty <= 0.0:
                logger.info(f"[KalshiTrader] Position for {ticker} ({side}) is already flat on Kalshi (0.00). Reconciling as closed.")
                return {
                    "success": True,
                    "mode": "LIVE",
                    "filled_count": requested_count,
                    "remaining_count": 0.0,
                    "exit_price": exit_price if exit_price > 0 else 0.50,
                    "fee_paid": 0.0,
                    "source": "kalshi_reconciled_flat",
                }
            # Clamp requested count to actual position held so Kalshi's reduce_only doesn't reject if position is smaller
            requested_count = min(requested_count, actual_side_qty)

        if not quote_data.get("success"):
            return quote_data
        if not 0.0 < exit_price < 1.0:
            return {"success": False, "error": f"No executable {side} bid is available to close this position."}

        # V2 prices always use the YES-price scale. See Kalshi's event order API:
        # To sell YES: submit an ask at YES bid (with 0.02 slippage cushion to cross book immediately)
        # To sell NO: submit a bid on YES at 1 - no_bid (with 0.02 slippage cushion)
        book_side = "ask" if side == "YES" else "bid"
        try:
            cushion = min(0.50, max(0.0, float(slippage_cushion)))
        except (TypeError, ValueError):
            cushion = 0.01
        if side == "YES":
            book_price = round(max(0.01, min(0.99, exit_price - cushion)), 2)
        else:
            book_price = round(min(0.99, max(0.01, (1.0 - exit_price) + cushion)), 2)

        client_order_id = str(uuid.uuid4())
        # Register as an exit BEFORE sending, so the order reconciler never mistakes it
        # (a NO exit shows up on Kalshi as a YES buy) for a new manual trade - even if the
        # response is lost.
        try:
            from backend.database import order_intents as _oi
            _oi.record_exit_order(client_order_id, quote_data.get("ticker", ticker), side)
        except Exception as _reg_err:
            logger.warning(f"[KalshiTrader] Could not register exit order {client_order_id}: {_reg_err}")
        path = "/trade-api/v2/portfolio/events/orders"
        payload = {
            "ticker": quote_data.get("ticker", ticker),
            "client_order_id": client_order_id,
            "side": book_side,
            "count": f"{requested_count:.2f}",
            "price": f"{book_price:.4f}",
            "time_in_force": "immediate_or_cancel",
            "self_trade_prevention_type": "taker_at_cross",
            "post_only": False,
            "cancel_order_on_pause": True,
            "reduce_only": True,
        }
        if quote_data.get("exchange_index") is not None:
            payload["exchange_index"] = quote_data["exchange_index"]
        try:
            resp = self.order_session.post(f"{BASE_URL}{path}", json=payload, headers=self._sign_headers("POST", path), timeout=5.0)
            if resp.status_code not in {200, 201}:
                err_text = resp.text.lower()
                if "reduce_only" in err_text or "no open position" in err_text or "cannot increase position" in err_text or "position is 0" in err_text:
                    logger.info(f"[KalshiTrader] Kalshi confirmed position already flat via reduce_only check: {resp.text}")
                    return {
                        "success": True,
                        "mode": "LIVE",
                        "filled_count": requested_count,
                        "remaining_count": 0.0,
                        "exit_price": exit_price if exit_price > 0 else 0.50,
                        "fee_paid": 0.0,
                        "source": "kalshi_confirmed_flat_reduce_only",
                    }
                return {"success": False, "error": f"Kalshi close rejected (HTTP {resp.status_code}): {resp.text}"}
            data = resp.json()
            filled_count = float(data.get("fill_count", "0") or "0")
            if filled_count <= 0:
                # Fast retry with fresh quote and wider buffer
                try:
                    fresh_quote = self.get_market_quote(ticker)
                    if fresh_quote.get("success"):
                        fresh_exit = float((fresh_quote.get("yes_bid") if side == "YES" else fresh_quote.get("no_bid")) or 0.0)
                        if 0.01 < fresh_exit < 0.99:
                            # For tight profit exits (cushion <= 0.01), keep tight retry cushion to avoid giving away profit.
                            # For emergency stop losses (cushion >= 0.03), allow wider retry cushion to ensure fill.
                            retry_cushion = cushion if cushion <= 0.01 else max(0.05, cushion)
                            retry_book_price = max(0.01, min(0.99, fresh_exit - retry_cushion)) if side == "YES" else min(0.99, max(0.01, (1.0 - fresh_exit) + retry_cushion))
                            retry_cid = str(uuid.uuid4())
                            try:
                                from backend.database import order_intents as _oi
                                _oi.record_exit_order(retry_cid, quote_data.get("ticker", ticker), side)
                            except Exception as _reg_err:
                                logger.warning(f"[KalshiTrader] Could not register exit order {retry_cid}: {_reg_err}")
                            retry_payload = dict(payload)
                            retry_payload["client_order_id"] = retry_cid
                            retry_payload["price"] = f"{retry_book_price:.4f}"
                            logger.info(f"[KalshiTrader] Close unfilled for {ticker} ({side}). Retrying once with fresh bid ${fresh_exit:.2f} (book_price={retry_book_price:.4f})...")
                            retry_resp = self.order_session.post(f"{BASE_URL}{path}", json=retry_payload, headers=self._sign_headers("POST", path), timeout=5.0)
                            if retry_resp.status_code in [200, 201]:
                                retry_data = retry_resp.json()
                                retry_filled = float(retry_data.get("fill_count", "0") or "0")
                                if retry_filled > 0:
                                    avg_bp = float(retry_data.get("average_fill_price", str(retry_book_price)) or retry_book_price)
                                    realized_exit = avg_bp if side == "YES" else (1.0 - avg_bp)
                                    avg_fee = float(retry_data.get("average_fee_paid", "0") or "0")
                                    self._cached_balance_time = 0.0
                                    logger.info(f"[KalshiTrader] Close retry SUCCEEDED: filled {retry_filled} contracts @ ${realized_exit:.4f}")
                                    return {
                                        "success": True,
                                        "mode": "LIVE",
                                        "order_id": retry_data.get("order_id", retry_cid),
                                        "client_order_id": retry_data.get("client_order_id", retry_cid),
                                        "filled_count": retry_filled,
                                        "remaining_count": max(0.0, requested_count - retry_filled),
                                        "exit_price": round(realized_exit, 4),
                                        "fee_paid": round(avg_fee * retry_filled, 4),
                                        "source": "kalshi_reduce_only_exit_retry",
                                    }
                except Exception as _re_err:
                    logger.warning(f"[KalshiTrader] Close retry error: {_re_err}")

                return {"success": False, "error": "Close order received no fill; the local trade remains open."}
            average_book_price = float(data.get("average_fill_price", str(book_price)) or book_price)
            realized_exit_price = average_book_price if side == "YES" else (1.0 - average_book_price)
            average_fee = float(data.get("average_fee_paid", "0") or "0")
            self._cached_balance_time = 0.0
            return {
                "success": True,
                "mode": "LIVE",
                "order_id": data.get("order_id", client_order_id),
                "client_order_id": data.get("client_order_id", client_order_id),
                "filled_count": filled_count,
                "remaining_count": max(0.0, requested_count - filled_count),
                "exit_price": round(realized_exit_price, 4),
                "fee_paid": round(average_fee * filled_count, 4),
                "source": "kalshi_reduce_only_exit",
            }
        except requests.exceptions.RequestException as e:
            logger.warning(
                f"[KalshiTrader] Close request timed out for {ticker} (client_order_id={client_order_id}). "
                f"Attempting reconciliation against live positions..."
            )
            reconciled = self._reconcile_after_timeout(
                ticker=quote_data.get("ticker", ticker),
                client_order_id=client_order_id,
                side=side,
                pre_positions=pre_positions,
                requested_count=requested_count,
                action="CLOSE",
                price=exit_price
            )
            if reconciled is not None:
                return reconciled
            return {
                "success": False,
                "error": f"Kalshi close request timed out and could not be confirmed against Kalshi positions: {e}. "
                         f"MANUAL VERIFICATION REQUIRED — check Kalshi positions before retrying.",
                "ambiguous": True,
                "client_order_id": client_order_id,
                "ticker": ticker,
            }
        except Exception as e:
            return {"success": False, "error": f"Kalshi close request failed: {e}"}

    def get_positions(self, fail_fast: Optional[bool] = None, force_refresh: bool = False) -> Dict[str, Any]:
        """
        Fetch current portfolio open positions (cached for 5.0s for sub-ms status polling).
        Protected with exponential backoff on HTTP 429 and network errors, or immediate fail-fast.
        """
        now_ts = time.time()
        with self._lock:
            if not force_refresh and self._cached_positions and (now_ts - getattr(self, '_cached_positions_time', 0.0) < 5.0):
                return self._cached_positions

        use_fail_fast = self.fail_fast if fail_fast is None else fail_fast
        path = "/trade-api/v2/portfolio/positions"
        max_attempts = 1 if use_fail_fast else 3
        backoff = 1.0
        for attempt in range(1, max_attempts + 1):
            try:
                headers = self._sign_headers("GET", path)
                resp = self.session.get(f"{BASE_URL}{path}", headers=headers, timeout=5.0)
                if resp.status_code == 429 or resp.status_code in [502, 503, 504]:
                    if resp.status_code == 429 and use_fail_fast:
                        logger.warning("[KalshiTrader] get_positions received HTTP 429 (fail_fast=True). Failing fast without sleep.")
                        return {"success": False, "error": f"Kalshi 429 rate limit exceeded: {resp.text}", "status_code": 429, "positions": []}
                    if attempt < max_attempts:
                        logger.warning(
                            f"[KalshiTrader] get_positions received HTTP {resp.status_code}, "
                            f"retrying in {backoff:.1f}s (attempt {attempt}/{max_attempts})..."
                        )
                        time.sleep(backoff)
                        backoff *= 2.0
                        continue
                if resp.status_code == 200:
                    data = resp.json()
                    res_obj = {"success": True, "positions": data.get("market_positions", [])}
                    with self._lock:
                        self._cached_positions = res_obj
                        self._cached_positions_time = time.time()
                    return res_obj
                return {"success": False, "error": resp.text, "positions": []}
            except (requests.exceptions.RequestException, requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
                if use_fail_fast:
                    logger.warning(f"[KalshiTrader] get_positions network error ({e}) with fail_fast=True. Failing fast without sleep.")
                    return {"success": False, "error": str(e), "positions": []}
                if attempt < max_attempts:
                    logger.warning(
                        f"[KalshiTrader] get_positions network error ({e}), "
                        f"retrying in {backoff:.1f}s (attempt {attempt}/{max_attempts})..."
                    )
                    time.sleep(backoff)
                    backoff *= 2.0
                    continue
                return {"success": False, "error": str(e), "positions": []}
    def get_settlements(self, limit: int = 100, fail_fast: Optional[bool] = None) -> Dict[str, Any]:
        """
        Fetch portfolio settlement history from /trade-api/v2/portfolio/settlements.
        """
        use_fail_fast = self.fail_fast if fail_fast is None else fail_fast
        path = f"/trade-api/v2/portfolio/settlements?limit={limit}"
        max_attempts = 1 if use_fail_fast else 3
        backoff = 1.0
        for attempt in range(1, max_attempts + 1):
            try:
                headers = self._sign_headers("GET", "/trade-api/v2/portfolio/settlements")
                resp = self.session.get(f"{BASE_URL}{path}", headers=headers, timeout=5.0)
                if resp.status_code == 429 or resp.status_code in [502, 503, 504]:
                    if resp.status_code == 429 and use_fail_fast:
                        return {"success": False, "error": f"Kalshi 429 rate limit exceeded: {resp.text}", "settlements": []}
                    if attempt < max_attempts:
                        time.sleep(backoff)
                        backoff *= 2.0
                        continue
                if resp.status_code == 200:
                    data = resp.json()
                    return {"success": True, "settlements": data.get("settlements", [])}
                return {"success": False, "error": resp.text, "settlements": []}
            except Exception as e:
                if attempt < max_attempts and not use_fail_fast:
                    time.sleep(backoff)
                    backoff *= 2.0
                    continue
                return {"success": False, "error": str(e), "settlements": []}

    def get_fills(self, ticker: Optional[str] = None, limit: int = 50, fail_fast: Optional[bool] = None) -> Dict[str, Any]:
        """
        Fetch execution fills history from /trade-api/v2/portfolio/fills.
        """
        use_fail_fast = self.fail_fast if fail_fast is None else fail_fast
        params = f"?limit={limit}"
        if ticker:
            params += f"&ticker={quote(ticker, safe='')}"
        path = f"/trade-api/v2/portfolio/fills{params}"
        max_attempts = 1 if use_fail_fast else 3
        backoff = 1.0
        for attempt in range(1, max_attempts + 1):
            try:
                headers = self._sign_headers("GET", "/trade-api/v2/portfolio/fills")
                resp = self.session.get(f"{BASE_URL}{path}", headers=headers, timeout=5.0)
                if resp.status_code == 429 or resp.status_code in [502, 503, 504]:
                    if resp.status_code == 429 and use_fail_fast:
                        return {"success": False, "error": f"Kalshi 429: {resp.text}", "fills": []}
                    if attempt < max_attempts:
                        time.sleep(backoff)
                        backoff *= 2.0
                        continue
                if resp.status_code == 200:
                    data = resp.json()
                    return {"success": True, "fills": data.get("fills", [])}
                return {"success": False, "error": resp.text, "fills": []}
            except Exception as e:
                if attempt < max_attempts and not use_fail_fast:
                    time.sleep(backoff)
                    backoff *= 2.0
                    continue
                return {"success": False, "error": str(e), "fills": []}

    def _extract_side_position(self, pos_entry: Dict[str, Any], side: str) -> float:
        """
        Extract contract count for the specified side (YES or NO) from a Kalshi position object.
        Supports both split sub-positions (yes_sub_position / no_sub_position) and net signed positions.
        """
        if not pos_entry or not isinstance(pos_entry, dict):
            return 0.0

        side_upper = str(side or "").upper().strip()
        if side_upper == "YES":
            if "yes_sub_position" in pos_entry and pos_entry["yes_sub_position"] is not None:
                try:
                    return float(pos_entry["yes_sub_position"] or 0)
                except (ValueError, TypeError):
                    pass
        elif side_upper == "NO":
            if "no_sub_position" in pos_entry and pos_entry["no_sub_position"] is not None:
                try:
                    return float(pos_entry["no_sub_position"] or 0)
                except (ValueError, TypeError):
                    pass

        pos_side = str(pos_entry.get("side", "")).upper().strip()
        raw_val = pos_entry.get("position_fp", pos_entry.get("position", pos_entry.get("position_count", pos_entry.get("count", 0))))
        try:
            val = float(raw_val or 0)
        except (ValueError, TypeError):
            val = 0.0

        if pos_side == side_upper:
            return abs(val)
        elif pos_side and pos_side != side_upper:
            return 0.0

        # Signed convention without explicit side: positive = YES, negative = NO
        if side_upper == "YES":
            return max(0.0, val)
        else:
            return max(0.0, -val)

    def _reconcile_after_timeout(
        self,
        ticker: str,
        client_order_id: str,
        side: str,
        pre_positions: Optional[list] = None,
        requested_count: float = 1.0,
        action: str = "BUY",
        price: Optional[float] = None,
        slippage_buffer: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Reconciles order status against live exchange positions following a network timeout.
        If a position change matching the attempted order is verified, returns a success
        response matching the standard fill response shape with source='reconciled_after_timeout'.
        Returns None if no matching exchange position change can be confirmed.
        """
        try:
            # P0-4 fix: bypass 5s positions cache on timeout reconciliation
            with self._lock:
                self._cached_positions_time = 0.0
            try:
                post_res = self.get_positions(force_refresh=True)
            except TypeError:
                post_res = self.get_positions()
            if not post_res.get("success"):
                logger.warning(f"[KalshiTrader] Reconciliation failed to fetch live positions: {post_res.get('error')}")
                return None

            post_positions = post_res.get("positions", [])
            pre_positions = pre_positions or []

            def _find_pos(pos_list, tk):
                for p in pos_list:
                    if isinstance(p, dict):
                        p_tk = str(p.get("ticker", "")).strip() or str(p.get("market_ticker", "")).strip()
                        if p_tk == str(tk).strip():
                            return p
                return {}

            pre_pos_entry = _find_pos(pre_positions, ticker)
            post_pos_entry = _find_pos(post_positions, ticker)

            pre_qty = self._extract_side_position(pre_pos_entry, side)
            post_qty = self._extract_side_position(post_pos_entry, side)

            side_upper = str(side or "").upper().strip()
            action_upper = str(action or "BUY").upper().strip()

            if action_upper == "BUY":
                delta = post_qty - pre_qty
                if delta > 0:
                    fill_count = round(delta, 2)
                    fill_price = float(price if price is not None else 0.50)
                    fill_cost = round(fill_price * fill_count, 4)
                    buf = float(slippage_buffer if slippage_buffer is not None else 0.04)
                    logger.info(
                        f"[KalshiTrader] Reconciled timeout for BUY order {client_order_id} on {ticker}: "
                        f"found position increase of {fill_count} {side_upper} (pre: {pre_qty}, post: {post_qty})"
                    )
                    return {
                        "success": True,
                        "mode": "LIVE",
                        "order_id": client_order_id,
                        "client_order_id": client_order_id,
                        "ticker": ticker,
                        "side": side_upper,
                        "action": "BUY",
                        "count": fill_count,
                        "requested_price": price,
                        "filled_price": fill_price,
                        "total_cost": fill_cost,
                        "slippage_buffer": buf,
                        "status": "FILLED",
                        "source": "reconciled_after_timeout",
                        "created_at": _calibrated_now_et().strftime("%Y-%m-%d %I:%M:%S %p ET"),
                        "message": f"Order reconciled after network timeout: confirmed +{fill_count} {side_upper} on {ticker}"
                    }
            elif action_upper in ["CLOSE", "SELL"]:
                delta = pre_qty - post_qty
                if delta > 0:
                    filled_count = round(delta, 2)
                    exit_price = float(price if price is not None else 0.50)
                    remaining = max(0.0, round(requested_count - filled_count, 4))
                    logger.info(
                        f"[KalshiTrader] Reconciled timeout for CLOSE order {client_order_id} on {ticker}: "
                        f"found position decrease of {filled_count} {side_upper} (pre: {pre_qty}, post: {post_qty})"
                    )
                    return {
                        "success": True,
                        "mode": "LIVE",
                        "order_id": client_order_id,
                        "client_order_id": client_order_id,
                        "filled_count": filled_count,
                        "remaining_count": remaining,
                        "exit_price": round(exit_price, 4),
                        "fee_paid": 0.0,
                        "source": "reconciled_after_timeout",
                        "message": f"Position close reconciled after network timeout: confirmed -{filled_count} {side_upper} on {ticker}"
                    }
        except Exception as err:
            logger.error(f"[KalshiTrader] Error during timeout reconciliation for {ticker}: {err}", exc_info=True)

        return None

    def _lookup_order_fill(self, ticker: str, client_order_id: str) -> Optional[Dict[str, Any]]:
        """Best-effort: find our own order by client_order_id and return its filled count.
        Only ever used to CONFIRM a fill after a lost response - never to deny one - so any
        error or unexpected response shape simply returns None and the caller falls back to
        the position check / ambiguous handling."""
        if not client_order_id:
            return None
        try:
            path = "/trade-api/v2/portfolio/orders"
            headers = self._sign_headers("GET", path)
            resp = self.session.get(f"{BASE_URL}{path}", params={"ticker": ticker, "limit": 100},
                                    headers=headers, timeout=5.0)
            if resp.status_code != 200:
                return None
            for order in (resp.json() or {}).get("orders", []) or []:
                if str(order.get("client_order_id", "")) != str(client_order_id):
                    continue
                fill = None
                for key in ("fill_count", "fill_count_fp", "taker_fill_count"):
                    if order.get(key) not in (None, ""):
                        try:
                            fill = float(order.get(key))
                            break
                        except (TypeError, ValueError):
                            pass
                if fill is None:
                    try:
                        fill = float(order.get("initial_count")) - float(order.get("remaining_count"))
                    except (TypeError, ValueError):
                        fill = None
                if fill and fill > 0:
                    return {"count": round(fill, 2), "order_id": order.get("order_id", client_order_id)}
                return None
        except Exception as e:
            logger.debug(f"[KalshiTrader] Order lookup by client_order_id failed for {ticker}: {e}")
        return None

    def _resolve_uncertain_buy(
        self,
        ticker: str,
        client_order_id: str,
        side: str,
        pre_positions: Optional[list],
        requested_count: float,
        price: float,
        slippage_buffer: float,
        err: Any,
    ) -> Dict[str, Any]:
        """A BUY request left our process but we never got a trustworthy answer (timeout,
        dropped connection, unreadable response...). Kalshi may have filled it. Try to confirm
        a fill (by order id, then by position change - retried once, since positions can lag
        a moment behind the fill). If nothing can be confirmed, return `ambiguous: True`, which
        callers must treat as "possibly traded" - never as a clean rejection they can retry."""
        for attempt in range(2):
            found = self._lookup_order_fill(ticker, client_order_id)
            if found:
                fill_count = found["count"]
                logger.info(f"[KalshiTrader] Confirmed fill after lost response via order lookup: "
                            f"{fill_count} {side.upper()} on {ticker} (client_order_id={client_order_id})")
                return {
                    "success": True,
                    "mode": "LIVE",
                    "order_id": found.get("order_id", client_order_id),
                    "client_order_id": client_order_id,
                    "ticker": ticker,
                    "side": side.upper(),
                    "action": "BUY",
                    "count": fill_count,
                    "requested_price": price,
                    "filled_price": price,
                    "total_cost": round(price * fill_count, 4),
                    "slippage_buffer": slippage_buffer,
                    "status": "FILLED",
                    "source": "reconciled_by_order_lookup",
                    "created_at": _calibrated_now_et().strftime("%Y-%m-%d %I:%M:%S %p ET"),
                }
            reconciled = self._reconcile_after_timeout(
                ticker=ticker,
                client_order_id=client_order_id,
                side=side,
                pre_positions=pre_positions,
                requested_count=float(requested_count),
                action="BUY",
                price=price,
                slippage_buffer=slippage_buffer,
            )
            if reconciled is not None:
                return reconciled
            if attempt == 0:
                if not getattr(self, "fail_fast", False):
                    time.sleep(1.5)
        logger.error(f"[KalshiTrader] BUY outcome UNKNOWN for {ticker} (client_order_id={client_order_id}): {err}")
        return {
            "success": False,
            "error": f"Order outcome could not be confirmed ({err}). "
                     f"MANUAL VERIFICATION REQUIRED — check Kalshi positions before retrying.",
            "ambiguous": True,
            "client_order_id": client_order_id,
            "ticker": ticker,
        }

    def cancel_order(self, order_id: str) -> bool:
        """Cancel a resting order on Kalshi by order_id."""
        oid = str(order_id or "").strip()
        if not oid or not self.is_authenticated():
            return False
        try:
            # Kalshi V2 updated endpoint: DELETE /trade-api/v2/portfolio/events/orders/{order_id}
            path = f"/trade-api/v2/portfolio/events/orders/{quote(oid, safe='')}"
            headers = self._sign_headers("DELETE", path)
            resp = self.order_session.delete(f"{BASE_URL}{path}", headers=headers, timeout=5.0)
            if resp.status_code in (200, 204):
                logger.info(f"[KalshiTrader] Canceled resting order {oid}")
                return True
            if resp.status_code == 404:
                # Order does not exist, was already canceled by IOC, or settled (clean no-op)
                return False
            if resp.status_code == 405:
                legacy_path = f"/trade-api/v2/portfolio/orders/{quote(oid, safe='')}"
                resp = self.order_session.delete(f"{BASE_URL}{legacy_path}", headers=self._sign_headers("DELETE", legacy_path), timeout=5.0)
                if resp.status_code in (200, 204):
                    logger.info(f"[KalshiTrader] Canceled resting order {oid} via fallback")
                    return True
            logger.debug(f"[KalshiTrader] cancel_order({oid}) returned HTTP {resp.status_code}: {resp.text[:120]}")
        except Exception as e:
            logger.warning(f"[KalshiTrader] Error canceling order {oid}: {e}")
        return False

    def cancel_resting_orders_for_ticker(self, ticker: str) -> int:
        """Cancel all resting orders for a specific ticker on this Kalshi account."""
        tk = str(ticker or "").strip()
        if not tk or not self.is_authenticated():
            return 0
        canceled = 0
        try:
            path = "/trade-api/v2/portfolio/orders"
            headers = self._sign_headers("GET", path)
            resp = self.session.get(
                f"{BASE_URL}{path}",
                params={"ticker": tk, "status": "resting", "limit": 50},
                headers=headers,
                timeout=5.0,
            )
            if resp.status_code == 200:
                for o in (resp.json() or {}).get("orders", []) or []:
                    oid = o.get("order_id")
                    if oid and self.cancel_order(oid):
                        canceled += 1
        except Exception as e:
            logger.debug(f"[KalshiTrader] cancel_resting_orders_for_ticker({tk}) failed: {e}")
        return canceled

    def place_order(self, *args, **kwargs) -> Dict[str, Any]:
        with self._order_submit_lock:
            return self._place_order_internal(*args, **kwargs)

    def place_sports_order(self, *args, **kwargs) -> Dict[str, Any]:
        with self._order_submit_lock:
            return self._place_sports_order_internal(*args, **kwargs)

    def _place_sports_order_internal(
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
        time_in_force: str = "immediate_or_cancel"
    ) -> Dict[str, Any]:
        """
        Executes an order on an exact Kalshi sports market contract (e.g. KXNFLGAME-..., KXATPMATCH-..., KXMLB-...).
        In dry_run=True, simulates fill against live quote or provided price.
        In dry_run=False, verifies the exact market on Kalshi, checks balance on Exchange 0 (Main/Cash),
        signs and submits an IOC limit order to Kalshi's V2 trade API.
        """
        use_fail_fast = self.fail_fast if fail_fast is None else fail_fast
        if getattr(self, "_is_global_singleton", False) and not dry_run:
            logger.error("[SAFEGUARD BLOCKED] Prevented live sports order on unauthenticated global KalshiTrader singleton.")
            return {
                "success": False,
                "status": "blocked",
                "error": "CRITICAL SAFEGUARD: Live orders on global KalshiTrader singleton are permanently disabled. Only explicit authenticated user sessions may execute live."
            }
        try:
            if not isinstance(count, (int, float)) or count <= 0:
                return {"success": False, "error": f"Invalid order count: {count}. Must be a positive whole integer."}
            if isinstance(count, float) and not count.is_integer():
                return {"success": False, "error": f"Invalid fractional contract count: {count}. Kalshi event contracts require whole integers."}
            count_int = int(count)
        except Exception:
            return {"success": False, "error": f"Invalid order count: {count}."}

        clean_ticker = str(ticker or "").strip()
        if not clean_ticker:
            return {"success": False, "error": "Missing sports market ticker."}

        side_clean = str(side or "").lower().strip()
        if side_clean not in ["yes", "no"]:
            return {"success": False, "error": f"Invalid side: {side}. Must be 'yes' or 'no'."}

        client_order_id = str(uuid.uuid4())
        buf = 0.04
        if slippage_buffer_dollars is not None:
            try:
                buf = max(0.0, min(float(slippage_buffer_dollars), 0.15))
            except (ValueError, TypeError):
                buf = 0.04

        # 1. Check for dummy/paper synthetic tickers
        is_dummy = (
            clean_ticker.startswith("KALSHI-") or
            clean_ticker.endswith("-MKT") or
            clean_ticker.endswith("_SYNTH") or
            not clean_ticker.startswith("KX")
        )

        # 2. ALWAYS fetch live quote before executing
        if not is_dummy:
            try:
                q = self.get_market_quote(clean_ticker)
                if not q.get("success"):
                    return {"success": False, "error": f"Failed to get live quote for {clean_ticker}: {q.get('error')}"}

                status = q.get("status", q.get("market", {}).get("status", "open")).lower()
                if status not in {"active", "open"}:
                    return {"success": False, "error": f"Market {clean_ticker} is not open for trading (status: {status})."}

                # Update limit_price_dollars to the true live ask
                if side_clean == "yes":
                    ask_val = q.get("yes_ask")
                    if ask_val is None:
                        m_obj = q.get("market", {})
                        ask_val = m_obj.get("yes_ask_dollars") or (float(m_obj.get("yes_ask", 0)) / 100.0 if m_obj.get("yes_ask") else None) or m_obj.get("last_price_dollars")
                else:
                    ask_val = q.get("no_ask")
                    if ask_val is None:
                        m_obj = q.get("market", {})
                        ask_val = m_obj.get("no_ask_dollars") or (float(m_obj.get("no_ask", 0)) / 100.0 if m_obj.get("no_ask") else None) or (1.0 - float(m_obj.get("last_price_dollars", 0.5)))

                if limit_price_dollars is None or buf > 0.0:
                    if ask_val is not None and 0.01 <= float(ask_val) <= 0.99:
                        limit_price_dollars = round(float(ask_val), 4)
            except Exception as e:
                logger.warning(f"Failed to fetch live quote for {clean_ticker}: {e}")

                # Direct native execution in ShadowTrader (no external bridge loopback)

        if is_dummy:
            return {
                "success": False,
                "error": f"Cannot execute {'paper' if dry_run else 'live'} order on synthetic or non-Kalshi ticker '{clean_ticker}'."
            }

        if dry_run:
            raw_price = float(limit_price_dollars) if (limit_price_dollars is not None and 0.01 <= float(limit_price_dollars) <= 0.99) else 0.50
            quote_res = self.get_market_quote(clean_ticker)
            if quote_res.get("success"):
                q_ask = quote_res.get("yes_ask") if side_clean == "yes" else quote_res.get("no_ask")
                if q_ask is not None and 0.01 <= float(q_ask) <= 0.99:
                    raw_price = float(q_ask)
            sim_ceil = min(0.99, raw_price + buf)
            filled_count = count_int
            sim_price = round(max(0.01, min(raw_price + buf + PAPER_LATENCY_TAX_DOLLARS, sim_ceil)), 2)
            fill_source = "estimated_top_of_book"
            book_fill = paper_buy_from_book(clean_ticker, side_clean, count_int, sim_ceil)
            if book_fill is not None:
                book_filled, book_vwap = book_fill
                if book_filled <= 0:
                    return {
                        "success": False,
                        "error": f"No {side_clean.upper()} liquidity on {clean_ticker} at or below ${sim_ceil:.2f} (simulated IOC missed, same as live)."
                    }
                filled_count = book_filled
                sim_price = round(max(0.01, min(book_vwap + PAPER_LATENCY_TAX_DOLLARS, sim_ceil)), 4)
                fill_source = "kalshi_order_book"

            from backend.btc.fees import kalshi_order_fee
            cost = round(sim_price * filled_count, 4)
            total_with_fee = round(cost + kalshi_order_fee(sim_price, filled_count), 4)
            if available_balance is not None:
                try:
                    avail = float(available_balance)
                except (TypeError, ValueError):
                    avail = None
                if avail is not None and total_with_fee > avail + 1e-9:
                    return {
                        "success": False,
                        "error": f"Insufficient paper balance: ${avail:.2f} available, ${total_with_fee:.2f} required (incl. fee)."
                    }
            return {
                "success": True,
                "mode": "PAPER",
                "order_id": f"sim_sports_{int(time.time())}_{uuid.uuid4().hex[:8]}",
                "client_order_id": client_order_id,
                "ticker": clean_ticker,
                "side": side_clean.upper(),
                "action": "BUY",
                "count": filled_count,
                "requested_count": count_int,
                "requested_price": raw_price,
                "filled_price": sim_price,
                "total_cost": cost,
                "slippage_buffer": buf,
                "latency_tax": PAPER_LATENCY_TAX_DOLLARS,
                "fill_source": fill_source,
                "status": "FILLED (SIMULATED)" if filled_count == count_int else "PARTIALLY FILLED (SIMULATED)",
                "created_at": _calibrated_now_et().strftime("%Y-%m-%d %I:%M:%S %p ET"),
                "message": f"Simulated sports BUY of {filled_count} {side_clean.upper()} on {clean_ticker} @ ${sim_price:.2f}"
            }

        # 2. LIVE order execution

        if not self.is_authenticated():
            return {
                "success": False,
                "error": "Kalshi API credentials not configured or private key invalid."
            }

        quote_res = self.get_market_quote(clean_ticker)
        if not quote_res.get("success"):
            # Clean ticker might be an event ticker (e.g. KXATPMATCH-26OCT05BELMUL) rather than a market ticker.
            # Attempt event lookup to resolve market ticker.
            try:
                ev_path = f"/trade-api/v2/events/{quote(clean_ticker, safe='')}"
                headers = {"Accept": "application/json", "User-Agent": "ApexProps-Trader/1.0"}
                if self.is_authenticated():
                    try:
                        headers = self._sign_headers("GET", ev_path)
                    except Exception:
                        pass
                ev_resp = self.session.get(
                    f"{BASE_URL}{ev_path}",
                    params={"with_nested_markets": True},
                    headers=headers,
                    timeout=5.0
                )
                if ev_resp.status_code == 200:
                    ev_data = ev_resp.json().get("event", {})
                    ev_markets = ev_data.get("markets", [])
                    if ev_markets:
                        open_markets = [m for m in ev_markets if str(m.get("status") or "").lower() in ("active", "open")]
                        cand_markets = open_markets if open_markets else ev_markets
                        chosen_m = cand_markets[0]
                        resolved_ticker = chosen_m.get("ticker")
                        if resolved_ticker:
                            logger.info(f"[KalshiTrader] Resolved event ticker '{clean_ticker}' to market ticker '{resolved_ticker}'")
                            clean_ticker = resolved_ticker
                            quote_res = self.get_market_quote(clean_ticker)
            except Exception as ev_err:
                logger.warning(f"[KalshiTrader] Failed event fallback lookup for {clean_ticker}: {ev_err}")

        if not quote_res.get("success"):
            return {
                "success": False,
                "error": f"Market '{clean_ticker}' verification failed: {quote_res.get('error', 'Market not open')}"
            }

        market_info = quote_res.get("market", {})
        close_time_str = market_info.get("close_time")
        if close_time_str:
            try:
                ct = datetime.fromisoformat(close_time_str.replace("Z", "+00:00"))
                sec_left = (ct - datetime.now(timezone.utc)).total_seconds()
                if sec_left < 30:
                    return {
                        "success": False,
                        "error": f"Sports market '{clean_ticker}' expires in {int(sec_left)}s (< 30s remaining). Order rejected."
                    }
            except Exception as e:
                logger.debug(f"close_time parse error: {e}")

        if side_clean == "yes":
            m_ask = market_info.get("yes_ask_dollars")
            if m_ask is None and market_info.get("yes_ask") is not None:
                m_ask = float(market_info.get("yes_ask")) / 100.0
            if m_ask is None:
                m_ask = market_info.get("last_price_dollars")
        else:
            m_ask = market_info.get("no_ask_dollars")
            if m_ask is None and market_info.get("no_ask") is not None:
                m_ask = float(market_info.get("no_ask")) / 100.0
            if m_ask is None and market_info.get("last_price_dollars") is not None:
                m_ask = round(1.0 - float(market_info.get("last_price_dollars")), 4)

        try:
            market_ask_flt = float(m_ask) if m_ask is not None else 0.50
        except (ValueError, TypeError):
            market_ask_flt = 0.50

        if limit_price_dollars is not None and 0.01 <= float(limit_price_dollars) <= 0.99:
            raw_price = float(limit_price_dollars)
        else:
            raw_price = market_ask_flt

        outcome_price = max(0.01, min(raw_price + buf, 0.99))
        if count_int > 1:
            l2_gate = evaluate_l2_slippage_gate(clean_ticker, side_clean, count_int, raw_price, max_vwap_slippage=min(buf, 0.025))
            if l2_gate.get("book_available") and l2_gate.get("safe_count", count_int) < count_int:
                logger.info(
                    f"[KalshiTrader] L2 Slippage Gate capped sports order {clean_ticker} from {count_int} -> "
                    f"{l2_gate['safe_count']} contracts (VWAP=${l2_gate['vwap']:.3f}, top_ask=${l2_gate['top_ask']:.2f})"
                )
                count_int = int(l2_gate["safe_count"])

        bal_res = self.get_balance(force_refresh=True)
        if not bal_res.get("success"):
            return {
                "success": False,
                "error": f"Unable to verify Kalshi live balance: {bal_res.get('error', 'Balance error')}"
            }

        target_ex = market_info.get("exchange_index")
        if target_ex is None:
            target_ex = 0
        else:
            try:
                target_ex = int(target_ex)
            except (ValueError, TypeError):
                target_ex = 0

        raw_bal = bal_res.get("raw", {})
        breakdown = raw_bal.get("balance_breakdown", [])

        total_live_bal = float(bal_res.get("balance_dollars", 0.0))
        ex0_bal = total_live_bal
        shard_bal = total_live_bal if target_ex == 0 else 0.0

        for b_item in breakdown:
            try:
                b_idx = int(b_item.get("exchange_index", 0))
                b_val = float(b_item.get("balance", 0.0))
                if b_idx == 0:
                    ex0_bal = b_val
                if b_idx == target_ex:
                    shard_bal = b_val
            except (ValueError, TypeError):
                pass

        est_cost = round(outcome_price * count_int, 4)
        est_fee = round(math.ceil(0.07 * count_int * outcome_price * (1.0 - outcome_price) * 100) / 100.0, 2)
        est_required = round(est_cost + est_fee + 0.02, 2)

        # Sweep logic: Do NOT auto-sweep into or out of Exchange 2 (Crypto Universe is strictly isolated)
        if shard_bal < est_required and int(target_ex) != 2:
            needed = round(math.ceil((est_required - shard_bal) * 100) / 100.0, 2)
            shard_bal = self._sweep_to_target_exchange(breakdown, target_ex, needed, shard_bal)

        live_balance = shard_bal
        if live_balance < est_cost:
            return {
                "success": False,
                "error": f"Insufficient funds: Balance ${live_balance:.2f} is less than required ${est_cost:.2f}."
            }

        tif_norm = str(time_in_force or "immediate_or_cancel").strip().lower()
        if tif_norm in ("good_til_cancelled", "good_til_canceled", "good_till_cancelled", "gtc"):
            tif_norm = "good_till_canceled"

        v2_side = "bid" if side_clean == "yes" else "ask"
        book_price = round(outcome_price if side_clean == "yes" else (1.0 - outcome_price), 2)
        v2_payload = {
            "ticker": clean_ticker,
            "client_order_id": client_order_id,
            "side": v2_side,
            "count": f"{count_int}.00",
            "price": f"{book_price:.4f}",
            "time_in_force": tif_norm,
            "self_trade_prevention_type": "taker_at_cross",
            "post_only": False,
            "cancel_order_on_pause": True,
            "reduce_only": False,
        }
        if target_ex is not None:
            v2_payload["exchange_index"] = target_ex

        pre_positions = []
        try:
            pre_res = self.get_positions()
            if pre_res.get("success"):
                pre_positions = pre_res.get("positions", [])
        except Exception as pre_err:
            logger.warning(f"[KalshiTrader] Failed to snapshot pre-order positions: {pre_err}")

        path = "/trade-api/v2/portfolio/events/orders"
        sent_cid = None
        sent_price = outcome_price
        max_order_attempts = 1 if use_fail_fast else 3
        order_backoff = 1.0

        try:
            for order_attempt in range(1, max_order_attempts + 1):
                headers = self._sign_headers("POST", path)
                sent_cid = client_order_id
                resp = self.order_session.post(f"{BASE_URL}{path}", json=v2_payload, headers=headers, timeout=5.0)
                if resp.status_code == 429:
                    if use_fail_fast:
                        logger.warning("[KalshiTrader] place_sports_order received HTTP 429 (fail_fast=True). Failing fast without sleep.")
                        return {
                            "success": False,
                            "error": f"Kalshi 429 rate limit exceeded: {resp.text}",
                            "status_code": 429,
                            "ambiguous": False
                        }
                    if order_attempt < max_order_attempts:
                        logger.warning(f"[KalshiTrader] place_sports_order received HTTP 429, backing off {order_backoff:.1f}s...")
                        time.sleep(order_backoff)
                        order_backoff *= 2.0
                        continue
                break

            if resp.status_code in [200, 201]:
                self._cached_balance_time = 0.0
                res_data = resp.json()
                fill_count = float(res_data.get("fill_count", "0") or "0")
                if fill_count == 0:
                    if tif_norm != "immediate_or_cancel" and res_data.get("order_id"):
                        return {
                            "success": True,
                            "mode": "LIVE",
                            "order_id": res_data.get("order_id", client_order_id),
                            "client_order_id": res_data.get("client_order_id", client_order_id),
                            "ticker": clean_ticker,
                            "side": side_clean.upper(),
                            "action": "BUY",
                            "count": count_int,
                            "requested_count": count_int,
                            "requested_price": raw_price,
                            "filled_price": raw_price,
                            "total_cost": round(raw_price * count_int, 4),
                            "slippage_buffer": buf,
                            "status": "RESTING",
                            "created_at": _calibrated_now_et().strftime("%Y-%m-%d %I:%M:%S %p ET"),
                            "raw_response": res_data
                        }
                    try:
                        fresh_q = self.get_market_quote(clean_ticker)
                        if fresh_q.get("success"):
                            fresh_m = fresh_q.get("market", {})
                            if side_clean == "yes":
                                fresh_ask = fresh_m.get("yes_ask_dollars") or (float(fresh_m.get("yes_ask", 0)) / 100.0 if fresh_m.get("yes_ask") else None)
                            else:
                                fresh_ask = fresh_m.get("no_ask_dollars") or (float(fresh_m.get("no_ask", 0)) / 100.0 if fresh_m.get("no_ask") else None)
                            if fresh_ask is not None:
                                f_ask = float(fresh_ask)
                                if 0.02 <= f_ask <= 0.95 and abs(f_ask - raw_price) <= 0.06:
                                    retry_price = max(0.01, min(f_ask + buf, 0.99))
                                    retry_bp = retry_price if side_clean == "yes" else (1.0 - retry_price)
                                    retry_cid = str(uuid.uuid4())
                                    new_payload = dict(v2_payload)
                                    new_payload["client_order_id"] = retry_cid
                                    new_payload["price"] = f"{retry_bp:.4f}"
                                    sent_cid = retry_cid
                                    sent_price = retry_price
                                    retry_resp = self.order_session.post(f"{BASE_URL}{path}", json=new_payload, headers=self._sign_headers("POST", path), timeout=5.0)
                                    if retry_resp.status_code in [200, 201]:
                                        retry_data = retry_resp.json()
                                        retry_fill = float(retry_data.get("fill_count", "0") or "0")
                                        if retry_fill > 0:
                                            avg_r_fill = float(retry_data.get("average_fill_price", str(retry_bp)) or str(retry_bp))
                                            avg_r_outcome = round(avg_r_fill if side_clean == "yes" else (1.0 - avg_r_fill), 4)
                                            return {
                                                "success": True,
                                                "mode": "LIVE",
                                                "order_id": retry_data.get("order_id", retry_cid),
                                                "client_order_id": retry_data.get("client_order_id", retry_cid),
                                                "ticker": clean_ticker,
                                                "side": side_clean.upper(),
                                                "action": "BUY",
                                                "count": retry_fill,
                                                "requested_count": count_int,
                                                "requested_price": f_ask,
                                                "filled_price": avg_r_outcome,
                                                "total_cost": round(avg_r_outcome * retry_fill, 4),
                                                "slippage_buffer": buf,
                                                "status": "FILLED",
                                                "created_at": _calibrated_now_et().strftime("%Y-%m-%d %I:%M:%S %p ET"),
                                                "raw_response": retry_data
                                            }
                    except Exception as retry_err:
                        logger.warning(f"[KalshiTrader] Sports IOC retry error: {retry_err}")
                        if sent_cid != client_order_id:
                            return self._resolve_uncertain_buy(
                                ticker=clean_ticker, client_order_id=sent_cid, side=side_clean,
                                pre_positions=pre_positions, requested_count=float(count_int),
                                price=sent_price, slippage_buffer=buf, err=retry_err,
                            )
                    return {
                        "success": False,
                        "error": "Kalshi Order Unfilled: IOC limit order did not cross the book due to price movement or low liquidity.",
                        "raw_response": res_data
                    }

                avg_book_fill = float(res_data.get("average_fill_price", str(book_price)) or str(book_price))
                avg_outcome_fill = round(avg_book_fill if side_clean == "yes" else (1.0 - avg_book_fill), 4)
                return {
                    "success": True,
                    "mode": "LIVE",
                    "order_id": res_data.get("order_id", client_order_id),
                    "client_order_id": res_data.get("client_order_id", client_order_id),
                    "ticker": clean_ticker,
                    "side": side_clean.upper(),
                    "action": "BUY",
                    "count": fill_count,
                    "requested_count": count_int,
                    "requested_price": raw_price,
                    "filled_price": avg_outcome_fill,
                    "total_cost": round(avg_outcome_fill * fill_count, 4),
                    "slippage_buffer": buf,
                    "status": "FILLED",
                    "created_at": _calibrated_now_et().strftime("%Y-%m-%d %I:%M:%S %p ET"),
                    "raw_response": res_data
                }
            else:
                err_text = resp.text
                user_msg = err_text
                try:
                    err_json = resp.json()
                    user_msg = err_json.get("error", {}).get("message") or err_json.get("message") or err_text
                except Exception:
                    pass
                return {
                    "success": False,
                    "order_id": "",
                    "ambiguous": False,
                    "error": f"Kalshi Order Rejected (HTTP {resp.status_code}): {user_msg}",
                    "payload_sent": v2_payload
                }
        except requests.exceptions.ConnectTimeout as e:
            return {
                "success": False,
                "order_id": "",
                "ambiguous": False,
                "error": f"Could not reach Kalshi (connect timeout); order not sent: {e}"
            }
        except Exception as e:
            if sent_cid is None:
                return {
                    "success": False,
                    "order_id": "",
                    "ambiguous": False,
                    "error": f"Order execution exception before sending: {str(e)}"
                }
            logger.warning(
                f"[KalshiTrader] Lost response for sports order {sent_cid} on {clean_ticker} ({type(e).__name__}: {e}). Checking for fill..."
            )
            return self._resolve_uncertain_buy(
                ticker=clean_ticker, client_order_id=sent_cid, side=side_clean,
                pre_positions=pre_positions, requested_count=float(count_int),
                price=sent_price, slippage_buffer=buf, err=e,
            )

    def _place_order_internal(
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
        max_fill_price_dollars: Optional[float] = None,
        min_price_floor_dollars: float = 0.45,
        **kwargs
    ) -> Dict[str, Any]:
        use_fail_fast = self.fail_fast if fail_fast is None else fail_fast
        if getattr(self, "_is_global_singleton", False) and not dry_run:
            logger.error("[SAFEGUARD BLOCKED] Prevented live order on unauthenticated global KalshiTrader singleton.")
            return {
                "success": False,
                "status": "blocked",
                "error": "CRITICAL SAFEGUARD: Live orders on global KalshiTrader singleton are permanently disabled. Only explicit authenticated user sessions may execute live."
            }
        """
        Executes a buy order on the specified contract side (YES = above target, NO = below target).
        In dry_run=True, simulates the trade against the same real-market constraints a live order
        would face: a verified, currently-open (non-synthetic) market, the same 30s expiry backstop,
        the same book-crossing slippage buffer plus a small latency tax, a simulated top-of-book depth
        (so a paper order can be partially filled or fully missed), and - if `available_balance` is
        given - a fail-closed affordability check.
        In dry_run=False, signs and sends the order to the Kalshi live API with strict safety bounds.

        `available_balance`: the caller's own balance-store reading (paper_balance.py for the
        single-user bot, a SaaS user's paper balance, etc.). Only used for dry_run; ignored for a
        live order, which checks Kalshi's real balance itself. Omit to skip the affordability check.
        """
        # H5: Validate contract count is a strictly positive whole integer
        try:
            if not isinstance(count, (int, float)) or count <= 0:
                return {"success": False, "error": f"Invalid order count: {count}. Must be a positive whole integer."}
            if isinstance(count, float) and not count.is_integer():
                return {"success": False, "error": f"Invalid fractional contract count: {count}. Kalshi event contracts require whole integers."}
            count_int = int(count)
        except Exception:
            return {"success": False, "error": f"Invalid order count: {count}."}

        side_clean = side.lower().strip()
        if side_clean not in ["yes", "no"]:
            return {"success": False, "error": f"Invalid side: {side}. Must be 'yes' or 'no'."}

        client_order_id = str(uuid.uuid4())

        # Slippage buffer: Default 0.04 or configurable dollar value clamped safely [0.00, 0.15]
        buf = 0.04
        explicit_slip_buf = slippage_buffer_dollars is not None
        if explicit_slip_buf:
            try:
                buf = max(0.0, min(float(slippage_buffer_dollars), 0.15))
            except (ValueError, TypeError):
                buf = 0.04
                explicit_slip_buf = False

        max_fill_cap: Optional[float] = None
        if max_fill_price_dollars is not None:
            try:
                max_fill_cap = round(float(max_fill_price_dollars), 4)
            except (ValueError, TypeError):
                max_fill_cap = None

        # ── 15-minute crypto entry chokepoint (restored 2026-12-18; paper and live) ──────
        # Every bot entry on a KX...15M contract passes through here, whatever path sent it
        # (master bot, SaaS copy trades, one-shot, RL scalper, Gemini every-interval, EIT
        # sniper, re-entries, scalp engine), so the corridor from entry_rules.json can't be
        # skipped. Fail-closed: any error evaluating it blocks the order rather than letting
        # it through.
        _series_prefix_crdr = str(ticker or "").strip().upper().split("-", 1)[0]
        if _series_prefix_crdr.startswith("KX") and _series_prefix_crdr.endswith("15M") and not is_manual:
            try:
                _limit_val_crdr = float(limit_price_dollars) if limit_price_dollars else 0.0
            except (TypeError, ValueError):
                _limit_val_crdr = 0.0
            try:
                from backend.btc.edge_model import (check_entry_rules,
                                                    corridor_bounds)
                _rules_ok, _rules_why = check_entry_rules(ticker, _limit_val_crdr)
                _corridor_min, _corridor_max = corridor_bounds()
            except Exception as _corr_err:
                logger.error(f"[KalshiTrader] 🛑 CORRIDOR GUARD FAILED on {ticker}: {_corr_err}. Blocking order (fail-closed).")
                return {"success": False, "status": "blocked",
                        "error": f"CORRIDOR GUARD FAILED (fail-closed): {_corr_err}"}
            if not _rules_ok:
                logger.warning(f"[KalshiTrader] 🛑 ENTRY CORRIDOR BLOCK on {ticker}: {_rules_why}")
                return {"success": False, "status": "blocked",
                        "error": f"ENTRY CORRIDOR BLOCK: {_rules_why}"}
            max_fill_cap = _corridor_max if max_fill_cap is None else min(max_fill_cap, _corridor_max)
            try:
                min_price_floor_dollars = max(float(min_price_floor_dollars), _corridor_min)
            except (TypeError, ValueError):
                min_price_floor_dollars = _corridor_min

        # 1. PAPER TRADING (SIMULATION) - models the same real-market constraints LIVE faces,
        # without requiring an authenticated Kalshi call (many paper-only accounts have no live
        # Kalshi credentials configured at all, so re-verifying via get_active_15m_market() here
        # would make paper trading depend on credentials it doesn't need and doesn't have).
        if dry_run:
            # Expiry and window-open backstop, derived from the ticker's own encoded close time (no network call) -
            # KXBTC15M-26SEP271015-15 closes at a time baked right into the ticker string. A ticker
            # that doesn't encode one (a test fixture, or a fabricated "_SYNTH" offline ticker)
            # simply skips this check rather than blocking, since we have nothing real to check it against.
            try:
                from backend.btc.market_results import market_close_epoch, get_calibrated_epoch
                close_epoch = market_close_epoch(ticker)
                now_epoch = get_calibrated_epoch()
            except Exception:
                close_epoch = None
                now_epoch = time.time()
            if close_epoch is not None:
                start_epoch = close_epoch - 900.0
                if now_epoch < start_epoch:
                    sec_until_start = start_epoch - now_epoch
                    logger.warning(
                        f"[KalshiTrader] Refusing paper order: contract '{ticker}' window has not opened yet "
                        f"({sec_until_start:.1f}s until candle start)."
                    )
                    return {
                        "success": False,
                        "error": f"Contract '{ticker}' window has not opened yet ({sec_until_start:.1f}s until candle start). Paper order rejected."
                    }
                sec_remaining = close_epoch - now_epoch
                if sec_remaining < 30:
                    return {
                        "success": False,
                        "error": f"Contract '{ticker}' expires in {int(sec_remaining)}s (< 30s remaining). Paper order rejected to mirror live behavior."
                    }

            # Fix A chokepoint: synthetic markets have fabricated prices and nothing real to settle
            # against, so no paper order may open on one (LIVE already refuses them).
            if "_SYNTH" in str(ticker).upper():
                return {"success": False, "error": f"'{ticker}' is a synthetic market with no real Kalshi contract; paper orders are disabled to mirror live."}

            # Same book-crossing slippage buffer a live order pays, plus a small fixed latency tax
            # standing in for the adverse drift that happens during a real order's network round
            # trip (paper has no such delay otherwise, which would make it strictly better-priced
            # than live for an identical signal). Rounded to whole cents.
            raw_price = float(limit_price_dollars) if limit_price_dollars is not None else 0.50
            eff_floor = float(min_price_floor_dollars) if not is_manual else 0.01
            if not is_manual and raw_price < eff_floor:
                floor_cents = int(round(eff_floor * 100))
                logger.warning(f"[KalshiTrader] 🛑 SUB-{floor_cents}¢ HARD BLOCK (paper): limit price ${raw_price:.2f} is not >= ${eff_floor:.2f}.")
                return {"success": False, "status": "blocked", "error": f"SUB-{floor_cents}¢ HARD BLOCK: limit price ${raw_price:.2f} is not >= ${eff_floor:.2f}."}
            if max_fill_cap is not None and raw_price > max_fill_cap + 1e-9:
                logger.warning(f"[KalshiTrader] 🛑 ABOVE-{int(round(max_fill_cap*100))}¢ HARD CAP (paper): limit price ${raw_price:.2f} > ${max_fill_cap:.2f}.")
                return {"success": False, "status": "blocked", "error": f"ABOVE-{int(round(max_fill_cap*100))}¢ HARD CAP: limit price ${raw_price:.2f} exceeds ${max_fill_cap:.2f} max fill cap."}
            paper_ceil = min(0.99, max_fill_cap) if max_fill_cap is not None else 0.99
            if max_fill_cap is not None:
                buf = min(buf, max(0.0, round(max_fill_cap - raw_price, 4)))
            if post_only:
                buf = 0.0
                simulated_price = round(max(0.01, min(raw_price, paper_ceil)), 2)
                fill_source = "maker_passive_limit"
                filled_count = count_int
            else:
                simulated_price = round(max(0.01, min(raw_price + buf + PAPER_LATENCY_TAX_DOLLARS, paper_ceil)), 2)
                sim_depth = _simulated_book_depth(ticker, f"entry_{side_clean}")
                filled_count = min(count_int, sim_depth) if sim_depth > 0 else count_int

                if sim_depth == 0:
                    return {
                        "success": False,
                        "error": f"No {side_clean.upper()} liquidity on {ticker} at or below ${min(paper_ceil, raw_price + buf):.2f} (simulated IOC missed, same as live)."
                    }

                fill_source = "estimated_top_of_book"

                # Fix D: walk Kalshi's real order book up to the same limit a live order would send
                # (ask + slippage buffer). For fast 1-click manual orders, fill immediately on live WS ask.
                book_fill = None if is_manual else paper_buy_from_book(ticker, side_clean, count_int, min(paper_ceil, raw_price + buf))
                if book_fill is not None:
                    book_filled, book_vwap = book_fill
                    if book_filled <= 0:
                        return {
                            "success": False,
                            "error": f"No {side_clean.upper()} liquidity on {ticker} at or below ${min(paper_ceil, raw_price + buf):.2f} (simulated IOC missed, same as live).",
                        }
                    filled_count = book_filled
                    simulated_price = round(max(0.01, min(book_vwap + PAPER_LATENCY_TAX_DOLLARS, raw_price + buf, paper_ceil)), 4)
                    fill_source = "kalshi_order_book"
                elif is_manual:
                    simulated_price = round(max(0.01, min(raw_price, paper_ceil)), 4)
                    filled_count = count_int
                    fill_source = "ws_instant_manual"

            cost = round(simulated_price * filled_count, 4)

            # Fail-closed affordability check, mirroring LIVE's own real-balance check (H4 above).
            # Opt-in: only enforced when the caller passes its own balance-store reading.
            if available_balance is not None:
                try:
                    avail = float(available_balance)
                except (TypeError, ValueError):
                    avail = None
                if avail is not None and cost > avail + 1e-9:
                    return {
                        "success": False,
                        "error": f"Insufficient paper balance: ${avail:.2f} available, ${cost:.2f} required."
                    }

            partial_note = ""
            return {
                "success": True,
                "mode": "PAPER",
                "order_id": f"sim_{client_order_id[:8]}",
                "ambiguous": False,
                "client_order_id": client_order_id,
                "ticker": ticker,
                "side": side_clean.upper(),
                "action": "BUY",
                "count": filled_count,
                "requested_count": count_int,
                "requested_price": raw_price,
                "filled_price": simulated_price,
                "total_cost": cost,
                "slippage_buffer": buf,
                "latency_tax": PAPER_LATENCY_TAX_DOLLARS,
                "fill_source": fill_source,
                "status": "FILLED (SIMULATED)" if filled_count == count_int else "PARTIALLY FILLED (SIMULATED)",
                "created_at": _calibrated_now_et().strftime("%Y-%m-%d %I:%M:%S %p ET"),
                "message": f"Simulated BUY of {filled_count} {side_clean.upper()} on {ticker} @ ${simulated_price:.2f}"
            }

        # Extract series_ticker from the passed ticker (e.g., "KXBTC15M-..." -> "KXBTC15M")
        series_t = "KXBTC15M"
        if ticker and ticker.startswith("KX"):
            series_t = ticker.split("-")[0]

        # Non-15M contracts (such as sports markets) route to sports order handler
        if not series_t.endswith("15M"):
            return self._place_sports_order_internal(
                ticker=ticker,
                side=side,
                count=count,
                limit_price_dollars=limit_price_dollars,
                dry_run=dry_run,
                slippage_buffer_dollars=slippage_buffer_dollars,
                available_balance=available_balance
            )

        # Fast-Path (S4): Use active market (passed snapshot from broadcaster/manual, cache, or fast fetch)
        # without redundant GET roundtrips. Requires >30s remaining and open window.
        _passed_snap = kwargs.get("market_snapshot")
        verified_market = (
            _passed_snap
            if (isinstance(_passed_snap, dict) and _passed_snap.get("ticker") == ticker and not _passed_snap.get("is_synthetic") and _passed_snap.get("close_time"))
            else None
        )
        if not verified_market:
            verified_market = self.get_active_15m_market(series_ticker=series_t, allow_synthetic=False, force_refresh=False, min_seconds_left=30, require_window_open=True)
        if not verified_market or verified_market.get("is_synthetic"):
            # Fallback to force refresh if cache empty
            verified_market = self.get_active_15m_market(series_ticker=series_t, allow_synthetic=False, force_refresh=True, min_seconds_left=30, require_window_open=True)
            if not verified_market or verified_market.get("is_synthetic"):
                return {
                    "success": False,
                    "error": f"No verified open Kalshi {series_t} market is available (>30s remaining and window open required). Live order was not submitted."
                }

        verified_ticker = verified_market.get("ticker") or verified_market.get("event_ticker", "")
        if not verified_ticker:
            return {"success": False, "error": "Verified market missing ticker information."}

        # Safeguard: Reject order if contract window has not opened yet or expires in less than 30 seconds
        close_time_str = verified_market.get("close_time")
        if close_time_str:
            try:
                ct = datetime.fromisoformat(close_time_str.replace("Z", "+00:00"))
                from backend.btc.market_results import get_calibrated_epoch
                now_epoch = get_calibrated_epoch()
                ct_epoch = ct.timestamp()
                start_epoch = ct_epoch - 900.0
                if now_epoch < start_epoch:
                    sec_until_start = start_epoch - now_epoch
                    logger.warning(
                        f"[KalshiTrader] Refusing live order: contract '{verified_ticker}' window has not opened yet "
                        f"({sec_until_start:.1f}s until candle start)."
                    )
                    return {
                        "success": False,
                        "error": f"Contract '{verified_ticker}' window has not opened yet ({sec_until_start:.1f}s until candle start). Live order rejected."
                    }
                sec_remaining = ct_epoch - now_epoch
                if sec_remaining < 30:
                    logger.warning(
                        f"[KalshiTrader] Refusing to place order: contract '{verified_ticker}' expires in {sec_remaining:.1f}s (< 30s remaining)."
                    )
                    return {
                        "success": False,
                        "error": f"Contract '{verified_ticker}' expires in {int(sec_remaining)}s (< 30s remaining). Live order rejected to prevent instant settlement."
                    }
            except Exception as e:
                logger.debug(f"close_time_str parse error: {e}")

        # Wrong-market guard (restored 2026-12-18): the caller's price and forecast
        # belong to the ticker it asked for. Silently swapping in a different verified
        # ticker places the order on a contract nobody evaluated -- block instead.
        if str(ticker or "").strip() != verified_ticker:
            logger.warning(
                f"[KalshiTrader] 🛑 WRONG MARKET: place_order() called with ticker='{ticker}' but the verified active market is '{verified_ticker}'. Live order not submitted."
            )
            return {
                "success": False,
                "status": "blocked",
                "error": f"Ticker '{ticker}' is not the active market ({verified_ticker}); live order not submitted.",
            }
        ticker = verified_ticker

        # Never invent a price (restored 2026-12-18): a missing or zero limit used to
        # silently become $0.65. Without a real contract price there is no order.
        if not limit_price_dollars or float(limit_price_dollars) <= 0:
            return {"success": False, "status": "blocked",
                    "error": f"No real contract price for {verified_ticker}; live order not submitted."}

        # Clamp price: if post_only, use raw limit price without taker slippage buffer
        raw_price = round(float(limit_price_dollars), 2)
        eff_floor = float(min_price_floor_dollars) if not is_manual else 0.01
        if not is_manual and raw_price < eff_floor:
            floor_cents = int(round(eff_floor * 100))
            logger.warning(f"[KalshiTrader] 🛑 SUB-{floor_cents}¢ HARD BLOCK (live): limit price ${raw_price:.2f} is not >= ${eff_floor:.2f}. Order rejected.")
            return {"success": False, "status": "blocked", "error": f"SUB-{floor_cents}¢ HARD BLOCK: limit price ${raw_price:.2f} is not >= ${eff_floor:.2f}."}
        if max_fill_cap is not None and raw_price > max_fill_cap + 1e-9:
            logger.warning(f"[KalshiTrader] 🛑 ABOVE-{int(round(max_fill_cap*100))}¢ HARD CAP (live): limit price ${raw_price:.2f} > ${max_fill_cap:.2f}. Order rejected.")
            return {"success": False, "status": "blocked", "error": f"ABOVE-{int(round(max_fill_cap*100))}¢ HARD CAP: limit price ${raw_price:.2f} exceeds ${max_fill_cap:.2f} max fill cap."}
        live_ceil = min(0.99, max_fill_cap) if max_fill_cap is not None else 0.99
        eff_buf = buf if explicit_slip_buf else max(buf, 0.02)
        if max_fill_cap is not None:
            eff_buf = min(eff_buf, max(0.0, round(max_fill_cap - raw_price, 4)))
        if post_only:
            outcome_price = round(max(0.01, min(raw_price, live_ceil)), 2)
        else:
            outcome_price = round(max(0.01, min(raw_price + eff_buf, live_ceil)), 2)
            if count_int > 1:
                l2_gate = evaluate_l2_slippage_gate(ticker, side_clean, count_int, raw_price, max_vwap_slippage=min(buf, 0.025))
                if l2_gate.get("book_available"):
                    if not l2_gate.get("allowed", True) or int(l2_gate.get("safe_count", 0)) <= 0:
                        logger.warning(
                            f"[KalshiTrader] 🛑 L2 Slippage Gate BLOCKED {ticker}: top ask ${l2_gate.get('top_ask', 0):.2f} "
                            f"jumped beyond expected ${raw_price:.2f} + slippage."
                        )
                        return {
                            "success": False,
                            "status": "blocked",
                            "error": f"L2 Slippage Gate: ask jumped to ${l2_gate.get('top_ask', 0):.2f} vs expected ${raw_price:.2f}.",
                        }
                    if l2_gate.get("safe_count", count_int) < count_int:
                        logger.info(
                            f"[KalshiTrader] L2 Slippage Gate capped 15m order {ticker} from {count_int} -> "
                            f"{l2_gate['safe_count']} contracts (VWAP=${l2_gate['vwap']:.3f}, top_ask=${l2_gate['top_ask']:.2f})"
                        )
                        count_int = int(l2_gate["safe_count"])

        # H4: Fail-closed balance check on live trading — always use real per-exchange breakdown
        # (never build raw={} from available_balance, which lacks balance_breakdown and forces shard_bal=0.0 on ex 2).
        bal_res = self.get_balance(force_refresh=False)
        if not bal_res.get("success") or not (bal_res.get("raw") or {}).get("balance_breakdown"):
            bal_res = self.get_balance(force_refresh=True)
        if not bal_res.get("success"):
            return {
                "success": False,
                "error": f"Live order aborted: Unable to verify Kalshi account balance ({bal_res.get('error', 'Balance check failed')})."
            }
        raw_bal = bal_res.get("raw", {})
        breakdown = raw_bal.get("balance_breakdown", [])
        total_live_bal = float(bal_res.get("balance_dollars", 0.0))
        target_ex = verified_market.get("exchange_index")
        if target_ex is None:
            target_ex = 0

        ex0_bal = total_live_bal
        shard_bal = total_live_bal if target_ex == 0 else 0.0

        for b_item in breakdown:
            try:
                b_idx = int(b_item.get("exchange_index", 0))
                b_val = float(b_item.get("balance", 0.0))
                if b_idx == 0:
                    ex0_bal = b_val
                if b_idx == target_ex:
                    shard_bal = b_val
            except (ValueError, TypeError):
                pass

        from backend.btc.fees import kalshi_order_fee
        est_cost = round(outcome_price * count_int + kalshi_order_fee(outcome_price, count_int), 4)

        # Sweep logic: Do NOT auto-sweep into or out of Exchange 2 (Crypto Universe is strictly isolated)
        if shard_bal < est_cost and int(target_ex) != 2:
            needed = round(math.ceil((est_cost - shard_bal) * 100) / 100.0, 2)
            shard_bal = self._sweep_to_target_exchange(breakdown, target_ex, needed, shard_bal)

        live_balance = shard_bal
        if live_balance < est_cost:
            return {
                "success": False,
                "error": f"Insufficient funds: Balance ${live_balance:.2f} on exchange {target_ex} is less than required ${est_cost:.2f}."
            }

        # V2 endpoint: POST /portfolio/events/orders
        # The V2 event book is always quoted from the YES side. "ask" is
        # economically a buy-NO, so a NO price must be converted to its
        # complementary YES price before submission.
        # count: fixed-point count string e.g. "1.00"
        # CRITICAL SAFETY INVARIANT: Never submit "good_till_canceled" or "post_only": True
        # in synchronous bot execution! Previously, post_only GTC orders returned fill_count=0
        # ("resting"), which the bot treated as an unfilled IOC failure while leaving the
        # live order resting on Kalshi's book — causing duplicate stacked orders on subsequent
        # 4s cycles and mislabeling the fills as MANUAL_KALSHI_SYNC.
        if post_only:
            # Convert passive maker price to a crossable taker limit price (market ask + buffer)
            raw_ask_val = verified_market.get(f"{side_clean}_ask")
            if raw_ask_val is not None and 0.01 <= float(raw_ask_val) <= 0.99:
                raw_price = round(float(raw_ask_val), 2)
            if max_fill_cap is not None and raw_price > max_fill_cap + 1e-9:
                logger.warning(f"[KalshiTrader] 🛑 ABOVE-{int(round(max_fill_cap*100))}¢ HARD CAP (post_only->taker): ask ${raw_price:.2f} > ${max_fill_cap:.2f}. Order rejected.")
                return {"success": False, "status": "blocked", "error": f"ABOVE-{int(round(max_fill_cap*100))}¢ HARD CAP: live ask ${raw_price:.2f} exceeds ${max_fill_cap:.2f} max fill cap."}
            maker_to_taker_buf = min(max(buf, 0.04), max(0.0, round(live_ceil - raw_price, 4))) if max_fill_cap is not None else max(buf, 0.04)
            outcome_price = round(max(0.01, min(raw_price + maker_to_taker_buf, live_ceil)), 2)
            post_only = False

        v2_side = "bid" if side_clean == "yes" else "ask"
        book_price = round(outcome_price if side_clean == "yes" else (1.0 - outcome_price), 2)
        v2_payload = {
            "ticker": ticker,
            "client_order_id": client_order_id,
            "side": v2_side,
            "count": f"{count_int}.00",
            "price": f"{book_price:.4f}",
            "time_in_force": "immediate_or_cancel",
            "self_trade_prevention_type": "taker_at_cross",
            "post_only": False,
            "cancel_order_on_pause": True,
            "reduce_only": False,
        }
        if "exchange_index" in verified_market and verified_market["exchange_index"] is not None:
            v2_payload["exchange_index"] = verified_market["exchange_index"]

        pre_positions = []
        if not kwargs.get("skip_pre_positions", False):
            try:
                pre_res = self.get_positions()
                if pre_res.get("success"):
                    pre_positions = pre_res.get("positions", [])
            except Exception as pre_err:
                logger.warning(f"[KalshiTrader] Failed to snapshot pre-order positions: {pre_err}")

        path = "/trade-api/v2/portfolio/events/orders"
        # M-AMBIG: once a request has left this process, any failure to read a clean answer
        # means Kalshi MAY have filled it. Track which order was last sent so every such
        # failure is resolved as "confirmed fill" or "ambiguous", never as a clean rejection.
        sent_cid = None
        sent_price = outcome_price
        max_order_attempts = 1 if use_fail_fast else 3
        order_backoff = 1.0
        try:
            for order_attempt in range(1, max_order_attempts + 1):
                headers = self._sign_headers("POST", path)
                # H6: Use order_session (max_retries=0) for mutating orders
                sent_cid = client_order_id
                resp = self.order_session.post(f"{BASE_URL}{path}", json=v2_payload, headers=headers, timeout=5.0)

                if resp.status_code == 429:
                    if use_fail_fast:
                        logger.warning(
                            f"[KalshiTrader] place_order received HTTP 429 (fail_fast=True). Failing fast without sleep."
                        )
                        return {
                            "success": False,
                            "error": f"Kalshi 429 rate limit exceeded: {resp.text}",
                            "status_code": 429,
                            "ambiguous": False
                        }
                    if order_attempt < max_order_attempts:
                        logger.warning(
                            f"[KalshiTrader] place_order received HTTP 429, backing off for {order_backoff:.1f}s "
                            f"(attempt {order_attempt}/{max_order_attempts})..."
                        )
                        time.sleep(order_backoff)
                        order_backoff *= 2.0
                        continue
                break

            if resp.status_code in [200, 201]:
                self._cached_balance_time = 0.0
                self._cached_market_times = {}
                res_data = resp.json()
                fill_count = float(res_data.get("fill_count", "0") or "0")
                if fill_count == 0:
                    # Safety guard: if Kalshi ever leaves an order resting despite IOC, cancel it immediately
                    resting_oid = res_data.get("order_id") or (res_data.get("order") or {}).get("order_id")
                    remaining_cnt = float(res_data.get("remaining_count", res_data.get("remaining_count_fp", "0")) or "0")
                    if resting_oid and (remaining_cnt > 0 or str(res_data.get("status", "")).lower() == "resting"):
                        self.cancel_order(resting_oid)

                    # ── FAST RETRY FOR IOC ORDERS ──
                    # If IOC order unfilled due to sub-second price movement, re-query active market and retry once
                    try:
                        fresh_market = self.get_active_15m_market(series_ticker=series_t, allow_synthetic=False, force_refresh=True, min_seconds_left=20)
                        if fresh_market and (fresh_market.get("ticker") or fresh_market.get("event_ticker")) == ticker:
                            fresh_ask = float(fresh_market.get(f"{side_clean}_ask") or 0.0)
                            retry_ceil = min(0.90, max_fill_cap) if max_fill_cap is not None else 0.90
                            retry_floor = max(0.02, eff_floor)
                            if max_fill_cap is not None and fresh_ask > max_fill_cap + 1e-9:
                                logger.info(f"[KalshiTrader] IOC retry skipped for {ticker}: fresh ask ${fresh_ask:.2f} > ${max_fill_cap:.2f} max fill cap.")
                            elif fresh_ask < retry_floor - 1e-9:
                                logger.info(f"[KalshiTrader] IOC retry skipped for {ticker}: fresh ask ${fresh_ask:.2f} < ${retry_floor:.2f} floor.")
                            elif retry_floor <= fresh_ask <= retry_ceil and abs(fresh_ask - raw_price) <= 0.06:
                                retry_count = count_int
                                retry_buf = min(eff_buf, max(0.0, round(live_ceil - fresh_ask, 4))) if max_fill_cap is not None else max(buf, 0.02)
                                new_outcome_price = round(max(0.01, min(fresh_ask + retry_buf, live_ceil)), 2)
                                while retry_count > 0 and (new_outcome_price * retry_count + kalshi_order_fee(new_outcome_price, retry_count)) > live_balance + 1e-9:
                                    retry_count -= 1

                                if retry_count >= 1:
                                    logger.info(f"[KalshiTrader] IOC unfilled at ${outcome_price:.2f}. Retrying once with fresh ask ${fresh_ask:.2f} (limit: ${new_outcome_price:.2f}, contracts: {retry_count}) for {ticker}...")
                                    new_book_price = new_outcome_price if side_clean == "yes" else (1.0 - new_outcome_price)
                                    retry_cid = str(uuid.uuid4())
                                    new_payload = dict(v2_payload)
                                    new_payload["client_order_id"] = retry_cid
                                    new_payload["count"] = f"{retry_count}.00"
                                    new_payload["price"] = f"{new_book_price:.4f}"

                                    retry_headers = self._sign_headers("POST", path)
                                    # From here on the retry is "sent": an error resolves it as ambiguous.
                                    sent_cid = retry_cid
                                    sent_price = new_outcome_price
                                    retry_resp = self.order_session.post(f"{BASE_URL}{path}", json=new_payload, headers=retry_headers, timeout=5.0)
                                    if retry_resp.status_code in [200, 201]:
                                        retry_data = retry_resp.json()
                                        retry_fill = float(retry_data.get("fill_count", "0") or "0")
                                        if retry_fill > 0:
                                            avg_retry_fill = float(retry_data.get("average_fill_price", str(new_book_price)) or str(new_book_price))
                                            avg_retry_outcome = round(
                                                avg_retry_fill if side_clean == "yes" else (1.0 - avg_retry_fill),
                                                4,
                                            )
                                            logger.info(f"[KalshiTrader] IOC retry SUCCEEDED: filled {retry_fill} {side_clean.upper()} @ ${avg_retry_outcome:.2f}")
                                            return {
                                                "success": True,
                                                "mode": "LIVE",
                                                "order_id": retry_data.get("order_id", retry_cid),
                                                "ambiguous": False,
                                                "client_order_id": retry_data.get("client_order_id", retry_cid),
                                                "ticker": ticker,
                                                "side": side_clean.upper(),
                                                "action": "BUY",
                                                "count": retry_fill,
                                                "requested_price": fresh_ask,
                                                "filled_price": avg_retry_outcome,
                                                "total_cost": round(avg_retry_outcome * retry_fill, 4),
                                                "slippage_buffer": buf,
                                                "status": "FILLED",
                                                "created_at": _calibrated_now_et().strftime("%Y-%m-%d %I:%M:%S %p ET"),
                                                "raw_response": retry_data
                                            }
                                        else:
                                            retry_oid = retry_data.get("order_id") or (retry_data.get("order") or {}).get("order_id")
                                            retry_rem = float(retry_data.get("remaining_count", retry_data.get("remaining_count_fp", "0")) or "0")
                                            if retry_oid and (retry_rem > 0 or str(retry_data.get("status", "")).lower() == "resting"):
                                                self.cancel_order(retry_oid)
                    except Exception as retry_err:
                        logger.warning(f"[KalshiTrader] IOC retry error: {retry_err}")
                        if sent_cid != client_order_id:
                            # The retry order itself was sent and we lost its answer - it may
                            # have filled. (The first order is known unfilled: fill_count == 0.)
                            return self._resolve_uncertain_buy(
                                ticker=ticker, client_order_id=sent_cid, side=side_clean,
                                pre_positions=pre_positions, requested_count=float(count_int),
                                price=sent_price, slippage_buffer=buf, err=retry_err,
                            )

                    return {
                        "success": False,
                        "error": "Kalshi Order Unfilled: IOC limit order did not cross the book due to price movement or low liquidity.",
                        "raw_response": res_data
                    }

                avg_book_fill = float(res_data.get("average_fill_price", str(book_price)) or str(book_price))
                avg_outcome_fill = round(
                    avg_book_fill if side_clean == "yes" else (1.0 - avg_book_fill),
                    4,
                )
                return {
                    "success": True,
                    "mode": "LIVE",
                    "order_id": res_data.get("order_id", client_order_id),
                    "ambiguous": False,
                    "client_order_id": res_data.get("client_order_id", client_order_id),
                    "ticker": ticker,
                    "side": side_clean.upper(),
                    "action": "BUY",
                    "count": fill_count,
                    "requested_price": raw_price,
                    "filled_price": avg_outcome_fill,
                    "total_cost": round(avg_outcome_fill * fill_count, 4),
                    "slippage_buffer": buf,
                    "status": "FILLED",
                    "created_at": _calibrated_now_et().strftime("%Y-%m-%d %I:%M:%S %p ET"),
                    "raw_response": res_data
                }
            else:
                err_text = resp.text
                if resp.status_code == 409 and "trading_is_paused" in err_text:
                    user_msg = "Kalshi Exchange Maintenance: Trading is paused for weekly maintenance until 5:00 AM EDT. Orders will resume at 5:00 AM EDT."
                elif "market_not_open" in err_text or "not open" in err_text.lower():
                    user_msg = "Kalshi Market Not Open: Waiting for 15M contract open window."
                else:
                    user_msg = err_text
                return {
                    "success": False,
                    "order_id": "",
                    "ambiguous": False,
                    "error": f"Kalshi Order Rejected (HTTP {resp.status_code}): {user_msg}",
                    "payload_sent": v2_payload
                }
        except requests.exceptions.ConnectTimeout as e:
            # The connection was never established, so the order never reached Kalshi.
            return {
                "success": False,
                "order_id": "",
                "ambiguous": False,
                "error": f"Could not reach Kalshi (connect timeout); order not sent: {e}"
            }
        except Exception as e:
            if sent_cid is None:
                return {
                    "success": False,
                    "order_id": "",
                    "ambiguous": False,
                    "error": f"Order execution exception before sending: {str(e)}"
                }
            # Timeout, dropped connection, unreadable/garbled response... after the request
            # was sent. It may have filled - confirm it or report it as ambiguous.
            logger.warning(
                f"[KalshiTrader] Lost the response for order {sent_cid} on {ticker} ({type(e).__name__}: {e}). "
                f"Checking Kalshi for a fill..."
            )
            return self._resolve_uncertain_buy(
                ticker=ticker, client_order_id=sent_cid, side=side_clean,
                pre_positions=pre_positions, requested_count=float(count_int),
                price=sent_price, slippage_buffer=buf, err=e,
            )

    def create_or_get_multivariate_market(
        self,
        legs: list,
        collection_ticker: str = "KXMVECROSSCATEGORY-R"
    ) -> dict:
        """
        Materializes or fetches an existing multivariate (combo/parlay) market on Kalshi
        from the specified multivariate event collection (default: KXMVECROSSCATEGORY-R).

        legs format:
            [{'event_ticker': '...', 'market_ticker': '...', 'side': 'yes'|'no'}]
        """
        if not self.is_authenticated():
            return {"success": False, "error": "Kalshi authentication required to instantiate combo market."}
        if not legs or len(legs) < 2:
            return {"success": False, "error": "At least 2 legs required to form a combo."}

        path = f"/trade-api/v2/multivariate_event_collections/{collection_ticker}"
        clean_legs = []
        for leg in legs:
            mkt = str(leg.get("market_ticker") or "").strip()
            evt = str(leg.get("event_ticker") or "").strip()
            sd = str(leg.get("side") or "yes").lower().strip()
            if not mkt or not evt:
                continue
            clean_legs.append({
                "event_ticker": evt,
                "market_ticker": mkt,
                "side": sd
            })

        if len(clean_legs) < 2:
            return {"success": False, "error": "Valid event and market tickers required for each leg."}

        body = {
            "selected_markets": clean_legs,
            "with_market_payload": True
        }

        try:
            headers = self._sign_headers("POST", path)
            headers["Content-Type"] = "application/json"
            resp = self.session.post(f"{BASE_URL}{path}", json=body, headers=headers, timeout=12.0)
            if resp.status_code in (200, 201):
                data = resp.json()
                return {
                    "success": True,
                    "market_ticker": data.get("market_ticker"),
                    "event_ticker": data.get("event_ticker"),
                    "market": data.get("market", {})
                }
            else:
                err_msg = resp.text
                try:
                    err_json = resp.json()
                    err_msg = err_json.get("error", {}).get("message") or err_msg
                except:
                    pass
                return {
                    "success": False,
                    "status_code": resp.status_code,
                    "error": f"Kalshi rejected multivariate combo market creation: {err_msg}"
                }
        except Exception as e:
            logger.error(f"[KalshiTrader] Error creating multivariate market: {e}")
            return {"success": False, "error": str(e)}

    def execute_mve_combo_rfq(
        self,
        combo_market_ticker: str,
        target_cost_dollars: float,
        target_ex: int = 1,
        max_yes_price: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Executes a live Multivariate Combo (MVE) order via Kalshi's RFQ + Quote Acceptance engine.
        1. Ensures sufficient balance on `target_ex` (default Exchange 1 for KXMVECROSSCATEGORY-R).
        2. Broadcasts an RFQ (`POST /trade-api/v2/communications/rfqs`) with `target_cost_dollars`.
        3. Polls market maker quotes (`GET /trade-api/v2/communications/quotes`), selects the best `no_bid_dollars`
           (lowest YES ask price), and accepts it (`PUT /trade-api/v2/communications/quotes/{quote_id}/accept`).
        4. Polls `GET /trade-api/v2/portfolio/fills` for up to 6.5s to return the confirmed fill.
        """
        if not self.is_authenticated():
            return {"success": False, "error": "Kalshi authentication required for RFQ combo execution."}

        wager = round(max(0.10, float(target_cost_dollars)), 4)
        bal_res = self.get_balance(force_refresh=True)
        if not bal_res.get("success"):
            return {"success": False, "error": f"Unable to verify Kalshi balance: {bal_res.get('error')}"}

        breakdown = bal_res.get("raw", {}).get("balance_breakdown", [])
        shard_bal = 0.0
        for b_item in breakdown:
            try:
                if int(b_item.get("exchange_index", -1)) == target_ex:
                    shard_bal = float(b_item.get("balance", 0.0))
            except Exception:
                pass

        total_bal = float(bal_res.get("balance_dollars", 0.0) or 0.0)
        _sweep_pad = 0.10 if wager >= 2.0 else 0.02
        req_bal = min(round(wager * 1.045 + _sweep_pad, 2), round(max(0.0, total_bal - 0.01), 2))
        if req_bal < wager:
            req_bal = round(wager, 2)
        if shard_bal < req_bal and int(target_ex) != 2:
            deficit = round(req_bal - shard_bal, 2)
            shard_bal = self._sweep_to_target_exchange(breakdown, target_ex, deficit, shard_bal)
            time.sleep(0.3)

        try:
            rfq_path = "/trade-api/v2/communications/rfqs"
            rfq_body = {
                "market_ticker": combo_market_ticker,
                "target_cost_dollars": f"{wager:.4f}",
                "rest_remainder": False
            }
            r_rfq = self.session.post(f"{BASE_URL}{rfq_path}", json=rfq_body, headers=self._sign_headers("POST", rfq_path), timeout=6.0)
            if r_rfq.status_code == 409:
                # If an open RFQ from our user already exists on this market, delete our open RFQs first and retry
                try:
                    r_my = self.session.get(
                        f"{BASE_URL}{rfq_path}",
                        params={"market_ticker": combo_market_ticker, "status": "open"},
                        headers=self._sign_headers("GET", rfq_path),
                        timeout=4.0,
                    )
                    if r_my.status_code == 200:
                        for _mrfq in r_my.json().get("rfqs", []):
                            _rid = _mrfq.get("id")
                            if _rid:
                                self.session.delete(
                                    f"{BASE_URL}{rfq_path}/{_rid}",
                                    headers=self._sign_headers("DELETE", f"{rfq_path}/{_rid}"),
                                    timeout=4.0,
                                )
                except Exception:
                    pass
                time.sleep(1.0)
                r_rfq = self.session.post(f"{BASE_URL}{rfq_path}", json=rfq_body, headers=self._sign_headers("POST", rfq_path), timeout=6.0)
            if r_rfq.status_code not in (200, 201):
                return {"success": False, "error": f"RFQ creation failed ({r_rfq.status_code}): {r_rfq.text}"}

            rfq_id = r_rfq.json().get("id")
            r_det = self.session.get(f"{BASE_URL}{rfq_path}/{rfq_id}", headers=self._sign_headers("GET", f"{rfq_path}/{rfq_id}"), timeout=5.0)
            creator_uid = r_det.json().get("rfq", {}).get("creator_user_id")

            time.sleep(1.5)
            q_path = "/trade-api/v2/communications/quotes"
            rq = self.session.get(
                f"{BASE_URL}{q_path}",
                params={"rfq_id": rfq_id, "rfq_creator_user_id": creator_uid},
                headers=self._sign_headers("GET", q_path),
                timeout=5.0
            )
            quotes = rq.json().get("quotes", []) if rq.status_code == 200 else []
            open_quotes = [q for q in quotes if q.get("status") == "open" and float(q.get("no_bid_dollars", 0)) > 0]
            open_quotes.sort(key=lambda x: float(x.get("no_bid_dollars", 0)), reverse=True)

            if not open_quotes:
                return {"success": False, "error": "No open market maker quotes received for combo RFQ."}

            best_q = open_quotes[0]
            qid = best_q["id"]
            no_bid = float(best_q["no_bid_dollars"])
            yes_price = round(1.0 - no_bid, 4)
            if max_yes_price is not None and yes_price > float(max_yes_price) + 1e-4:
                return {
                    "success": False,
                    "error": f"Combo RFQ quote price ${yes_price:.2f} exceeds max allowed ${float(max_yes_price):.2f}."
                }
            est_contracts = float(best_q.get("no_contracts_fp") or 1.0)

            acc_path = f"/trade-api/v2/communications/quotes/{qid}/accept"
            r_acc = self.order_session.put(
                f"{BASE_URL}{acc_path}",
                json={"accepted_side": "no"},
                headers=self._sign_headers("PUT", acc_path),
                timeout=6.0
            )
            if r_acc.status_code not in (200, 204):
                return {"success": False, "error": f"Quote acceptance rejected ({r_acc.status_code}): {r_acc.text}"}

            # Wait up to 8.0s for maker confirmation (3s window) + HVM execution timer (1s) + fill indexing
            fills_path = "/trade-api/v2/portfolio/fills"
            for _ in range(8):
                time.sleep(1.0)
                rf = self.session.get(
                    f"{BASE_URL}{fills_path}",
                    params={"ticker": combo_market_ticker, "limit": 5},
                    headers=self._sign_headers("GET", fills_path),
                    timeout=5.0
                )
                if rf.status_code == 200:
                    fills = rf.json().get("fills", [])
                    if fills:
                        f0 = fills[0]
                        f_cnt = float(f0.get("count_fp") or est_contracts)
                        f_price = float(f0.get("yes_price_dollars") or yes_price)
                        f_fee = float(f0.get("fee_cost") or 0.0)
                        return {
                            "success": True,
                            "mode": "LIVE",
                            "order_id": f0.get("order_id") or qid,
                            "fill_id": f0.get("fill_id") or f0.get("trade_id"),
                            "client_order_id": rfq_id,
                            "ticker": combo_market_ticker,
                            "side": "YES",
                            "action": "BUY",
                            "count": f_cnt,
                            "filled_price": f_price,
                            "fee_cost": f_fee,
                            "total_cost": round(f_cnt * f_price + f_fee, 4),
                            "status": "FILLED",
                            "raw_response": f0
                        }
                # Check if market maker cancelled the quote during the 3s confirmation window
                try:
                    rq_chk = self.session.get(f"{BASE_URL}/trade-api/v2/communications/quotes/{qid}", headers=self._sign_headers("GET", f"/trade-api/v2/communications/quotes/{qid}"), timeout=4.0)
                    if rq_chk.status_code == 200:
                        q_st = str(rq_chk.json().get("quote", {}).get("status") or "").lower()
                        if q_st in ("cancelled", "canceled", "rejected", "expired"):
                            return {"success": False, "error": f"Market maker cancelled/expired quote ({q_st}) during confirmation window."}
                except Exception:
                    pass

            return {"success": False, "error": "Combo RFQ quote was not confirmed/filled by market maker within timeout."}
        except Exception as e:
            logger.error(f"[KalshiTrader] execute_mve_combo_rfq error: {e}")
            return {"success": False, "error": str(e)}

def filled_count(order_res: Dict[str, Any], fallback):
    """Contracts actually filled according to a place_order() result. An IOC order (or a
    simulated paper order) can fill only part of what was requested, so records, P&L and
    risk must use this rather than the requested count. Whole numbers come back as ints."""
    try:
        filled = float((order_res or {}).get("count", fallback))
    except (TypeError, ValueError):
        return fallback
    if filled <= 0:
        return fallback
    return int(filled) if filled.is_integer() else round(filled, 2)

kalshi_trader = KalshiTrader()

def get_authenticated_trader_for_user(user_or_id, fail_fast: bool = False) -> Optional[KalshiTrader]:
    """
    Returns an authenticated KalshiTrader instance using the user's RSA keys stored in users.db,
    or None if credentials are missing or invalid.
    """
    try:
        from backend.database.models import get_user_by_id
        from backend.auth.security import decrypt_kalshi_key
        user = get_user_by_id(user_or_id) if isinstance(user_or_id, int) else user_or_id
        if not user:
            return None
        key_id = user.get("kalshi_key_id")
        enc_priv = user.get("kalshi_priv_key_encrypted")
        if not key_id or not enc_priv:
            return None
        priv_pem = decrypt_kalshi_key(enc_priv)
        if not priv_pem:
            return None
        kt = KalshiTrader(key_id=key_id, private_key_pem=priv_pem, fail_fast=fail_fast)
        if kt.is_authenticated():
            return kt
        return None
    except Exception as e:
        logger.error(f"[KalshiTrader] Error resolving authenticated trader for user: {e}")
        return None
