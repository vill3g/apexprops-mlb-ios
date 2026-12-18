import logging
import os

# Hardware Acceleration & AVX2/oneDNN SIMD Vectorization
try:
    from backend.core.hardware_accelerator import initialize_hardware_acceleration
    initialize_hardware_acceleration(6)
except Exception:
    os.environ["OMP_NUM_THREADS"] = "6"
    os.environ["MKL_NUM_THREADS"] = "6"
    os.environ["OPENBLAS_NUM_THREADS"] = "6"
    os.environ["NUMEXPR_NUM_THREADS"] = "6"
    os.environ["KMP_BLOCKTIME"] = "0"

import asyncio
import json
import re
import sqlite3
import sys
import threading
from contextlib import asynccontextmanager

import requests.exceptions

if sys.platform == "win32":
    try:
        # Use WindowsProactorEventLoopPolicy to support asyncio subprocesses (required by Playwright)
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
        logging.getLogger(__name__).warning(f"Failed to set Windows event loop policy: {e}")

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)
# app-file-logging (audit 2026-12-18): persist this process's logs to logs/server.log no
# matter how the server was launched (watchdog, launch_desktop.py, or a terminal).
try:
    from backend.core.app_logging import install_file_logging
    install_file_logging("server")
except Exception as _app_log_err:
    logger.warning(f"[Logging] could not attach logs/server.log: {_app_log_err}")
"""
FastAPI Application for ApexProps MLB & International Baseball Engine.
Serves REST API and hosts the graphical user interface.
"""

from enum import Enum
from typing import Optional

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field


class ScalpConfigUpdate(BaseModel):
    """Validated input model for scalp engine configuration updates."""
    enabled: Optional[bool] = None
    mode: Optional[str] = Field(None, pattern="^(PAPER|LIVE)$")
    price_move_threshold: Optional[float] = Field(None, ge=0.01, le=10.0)
    profit_target: Optional[float] = Field(None, ge=0.01, le=50.0)
    loss_target: Optional[float] = Field(None, ge=0.01, le=50.0)
    take_profit_atr: Optional[float] = Field(None, ge=0.1, le=20.0)
    max_contracts: Optional[int] = Field(None, ge=1, le=500)
    max_trades_per_interval: Optional[int] = Field(None, ge=1, le=50)
    interval_seconds: Optional[int] = Field(None, ge=60, le=86400)
    minimum_conviction: Optional[str] = Field(None, pattern="^(A\\+|A|B\\+|B|C|D)$")

class DirectionEnum(str, Enum):
    ABOVE = "ABOVE"
    BELOW = "BELOW"
    BUY = "BUY"
    SELL = "SELL"
    AI_START = "AI_START"
    YES = "YES"
    NO = "NO"
import hmac
import os
import time

from backend.btc.indicators import add_all_indicators


def _setup_socket_exception_handler():
    """Silently catch benign client drops on Windows (e.g. mobile lock screen, Wi-Fi handoff)."""
    try:
        loop = asyncio.get_running_loop()
        def _silent_network_disconnect_handler(loop, context):
            exc = context.get("exception")
            if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
                return
            if isinstance(exc, OSError) and getattr(exc, "winerror", None) in (64, 121, 10053, 10054):
                return
            loop.default_exception_handler(context)
        loop.set_exception_handler(_silent_network_disconnect_handler)
        logger.info("[Startup] Windows socket disconnect handler installed.")
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
        logger.warning(f"[Startup] Could not set loop exception handler: {e}")

def _start_liquidation_feed():
    """Safe startup hook — won't crash the server if the stream fails."""
    try:
        from backend.btc.liquidation_stream import \
            start_stream as start_liquidation_stream
        start_liquidation_stream()
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
        logger.warning(f"[Startup] Liquidation stream failed to start: {e}. Trading will continue without live liquidation data.")

@asynccontextmanager
async def lifespan(app: FastAPI):
    # 1. Windows socket drop handler
    _setup_socket_exception_handler()

    # Ensure only ONE uvicorn process runs background feeds, market cache, and worker loops.
    # Secondary ports (e.g. 8057 when 8058 is primary, or IN_PROCESS_WORKER=0) serve HTTP only.
    _bg_enabled = os.environ.get("IN_PROCESS_WORKER", "1").strip().lower() not in ("0", "false", "no")
    _bg_singleton_lock = None
    if _bg_enabled:
        try:
            from backend.database.models import CrossProcessLock
            _bg_singleton_lock = CrossProcessLock("uvicorn_bg_singleton", timeout=0.0)
            if not _bg_singleton_lock.acquire(blocking=False):
                _bg_singleton_lock = None
                _bg_enabled = False
                logger.info("[Startup] Another uvicorn process holds uvicorn_bg_singleton; running as HTTP-only worker (skipping duplicate background loops).")
        except Exception as _bg_lock_err:
            logger.warning(f"[Startup] uvicorn_bg_singleton check failed ({_bg_lock_err}); continuing.")
    else:
        logger.info("[Startup] IN_PROCESS_WORKER=0; running as HTTP-only worker (skipping background loops).")

    if _bg_enabled:
        # 2. Liquidation websocket feed
        _start_liquidation_feed()
        # 2.2 OKX flow logger (taker volume, long/short, open interest) so ML history builds up
        try:
            from backend.btc.okx_flow_collector import start_collector as _start_okx_flow
            _start_okx_flow()
        except Exception as e:
            logger.warning(f"[Startup] OKX flow collector failed to start: {e}")
        # 2.5 Kalshi WebSocket feed + BTC active contract background poller (P2-1)
        try:
            from backend.btc.kalshi_trader import kalshi_trader
            from backend.btc.kalshi_ws import start_kalshi_ws
            if kalshi_trader:
                start_kalshi_ws(kalshi_trader)
        except Exception as e:
            logger.warning(f"[Startup] Kalshi WebSocket failed to start: {e}")
        # 2.6 Kalshi 15m settlement history recorder (BTC + ETH) for audits / pattern research
        try:
            from backend.btc.history_recorder import start_recorder
            start_recorder()
        except Exception as e:
            logger.warning(f"[Startup] History recorder failed to start: {e}")
        try:
            from backend.btc.kalshi_client import start_kalshi_background_poller
            start_kalshi_background_poller()
        except Exception as e:
            logger.warning(f"[Startup] Kalshi BTC poller failed to start: {e}")
        # 2.6 & 3. Kalshi Live Market Cache, self-healing position reconciler & sports cache warm-up in background
        def _startup_bg_tasks():
            try:
                from backend.engine.kalshi_market_cache import get_market_cache_instance, USE_MARKET_CACHE
                if USE_MARKET_CACHE:
                    get_market_cache_instance().start()
                    logger.info("[Startup] Kalshi Live Market Cache initialized & background engine started.")
            except Exception as e:
                logger.warning(f"[Startup] Kalshi Live Market Cache failed to start: {e}")
            try:
                from backend.database.trade_repository import reconcile_expired_open_trades
                reconciled = reconcile_expired_open_trades()
                if reconciled > 0:
                    logger.info(f"[Startup] Self-healed {reconciled} expired open trades.")
            except Exception as e:
                logger.warning(f"[Startup] Startup position reconciliation skipped: {e}")
            try:
                from backend.routes.engine_sports import prewarm_sports_events_cache
                prewarm_sports_events_cache()
            except Exception as e:
                logger.debug(f"[Startup] Sports events warm-up skipped: {e}")

            def _sqlite_wal_maintenance_loop():
                import gc
                data_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
                db_files = (
                    "trades.db",
                    "users.db",
                    "kalshi_markets_cache.db",
                    "sports_ladder.db",
                    "sports_data.db",
                )
                while True:
                    for db_name in db_files:
                        db_path = os.path.join(data_dir, db_name)
                        if os.path.exists(db_path):
                            try:
                                with sqlite3.connect(db_path, timeout=5.0) as conn:
                                    conn.execute("PRAGMA wal_checkpoint(PASSIVE);")
                                    conn.execute("PRAGMA optimize;")
                            except Exception:
                                pass
                    try:
                        gc.collect()
                    except Exception:
                        pass
                    time.sleep(600)

            import threading as _wal_th
            _wal_th.Thread(target=_sqlite_wal_maintenance_loop, daemon=True, name="SQLiteWalMaintenance").start()

        import threading as _th
        _th.Thread(target=_startup_bg_tasks, daemon=True, name="StartupBgTasks").start()
        # 4. Background autotrader & watchdog
        start_background_tasks()
        # 5. High-frequency spot streamer for synthetic settlement index
        try:
            from backend.btc.spot_streamer import start_spot_streamer
            start_spot_streamer()
            logger.info("[Startup] Sub-second Kraken spot streamer launched.")
        except Exception as e:
            logger.warning(f"[Startup] Spot streamer failed to start: {e}")
    yield
    # Shutdown hooks
    if _bg_enabled:
        try:
            from backend.btc.spot_streamer import stop_spot_streamer
            stop_spot_streamer()
            logger.info("[Shutdown] Spot streamer stopped.")
        except Exception as e:
            logger.warning(f"[Shutdown] Spot streamer stop error: {e}")
    if _bg_singleton_lock is not None:
        try:
            _bg_singleton_lock.release()
        except Exception:
            pass

# Interactive API docs (/docs, /redoc, /openapi.json) are off by default so the public
# tunnel doesn't advertise every endpoint. Set ENABLE_API_DOCS=1 in .env to turn them on.
try:
    from dotenv import load_dotenv as _load_dotenv
    _load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"), override=True)
except ImportError:
    pass
_API_DOCS = os.environ.get("ENABLE_API_DOCS", "").strip().lower() in ("1", "true", "yes")

app = FastAPI(
    title="BTC 15M Pattern & Confluence Engine",
    version="4.0.0",
    description="Real-time Bitcoin 15-Minute Pattern & Confluence Analyzer.",
    lifespan=lifespan,
    docs_url="/docs" if _API_DOCS else None,
    redoc_url="/redoc" if _API_DOCS else None,
    openapi_url="/openapi.json" if _API_DOCS else None,
)
from fastapi.middleware.gzip import GZipMiddleware

from collections import OrderedDict
import time
from urllib.parse import parse_qs as _edge_parse_qs, urlsplit as _edge_urlsplit
from fastapi.responses import JSONResponse

_RATE_LIMIT_MAX_IPS = 10000
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
_NO_CACHE_EXTS = (".html", ".js", ".css", ".json", ".webmanifest")

_CSP_HEADER_BYTES = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' 'unsafe-eval' https://cdn.tailwindcss.com https://unpkg.com https://s3.tradingview.com; "
    "style-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com https://fonts.googleapis.com; "
    "font-src 'self' https://cdnjs.cloudflare.com https://fonts.gstatic.com; "
    "img-src 'self' data: https:; "
    "connect-src 'self' http: https: ws: wss:;"
).encode("latin-1")

app.add_middleware(GZipMiddleware, minimum_size=500, compresslevel=5)

from backend.database.models import init_db

init_db()
from backend.auth.routes import router as auth_router

app.include_router(auth_router)
from backend.auth.admin_routes import router as auth_admin_router

app.include_router(auth_admin_router)
from backend.routes.trading import router as trading_router

app.include_router(trading_router)
from backend.routes.engine import router as engine_router, _engine_root_router as engine_root_router

app.include_router(engine_root_router)
app.include_router(engine_router)
# Investments/Stocks router disabled (phased out)
_game_info_cache: dict = {}
_GAME_INFO_CACHE_MAX = 1000
_GAME_INFO_CACHE_TTL = 1800
_GAME_INFO_TICKER_RE = re.compile(r"^[A-Za-z0-9_-]{3,80}$")
_game_info_cache_lock = threading.Lock()


@app.get("/api/cross-asset/correlation")
def api_cross_asset_correlation():
    """Returns real-time rolling 15m Pearson correlation matrix and decoupling flags across 5 assets."""
    try:
        from backend.btc.cross_asset_arbiter import get_rolling_correlation_matrix
        return {"success": True, "data": get_rolling_correlation_matrix()}
    except Exception as e:
        return {"success": False, "error": str(e)}


@app.get("/api/public/game_info")
def public_game_info(tickers: str = ""):
    """Game/match name and start time for Kalshi sports market tickers (open-positions display).
    Uses Kalshi's public milestones API by event ticker; cached 30 minutes per event."""
    import requests as _rq
    out = {}
    now = time.time()
    raw_tickers = [x.strip() for x in tickers.split(",") if x.strip()][:15]
    for mt in raw_tickers:
        if not _GAME_INFO_TICKER_RE.match(mt):
            continue
        ev = mt.rsplit("-", 1)[0] if mt.count("-") >= 2 else mt
        if not _GAME_INFO_TICKER_RE.match(ev):
            continue
        with _game_info_cache_lock:
            hit = _game_info_cache.get(ev)
        if not hit or now - hit[0] > _GAME_INFO_CACHE_TTL:
            info = None
            try:
                r = _rq.get("https://api.elections.kalshi.com/trade-api/v2/milestones",
                            params={"related_event_ticker": ev, "limit": 5}, timeout=6)
                ms = r.json().get("milestones", []) if r.status_code == 200 else []
                m = next((x for x in ms if (x.get("details") or {}).get("main_game_event_ticker") == ev), ms[0] if ms else None)
                if m:
                    d = m.get("details") or {}
                    extra = " ".join(x for x in [d.get("tournament_name") or d.get("league") or d.get("competition"), d.get("round")] if x)
                    info = {"title": m.get("title"), "start": m.get("start_date"),
                            "status": d.get("status") or m.get("status"), "extra": extra}
                if not info:
                    r = _rq.get(f"https://api.elections.kalshi.com/trade-api/v2/events/{ev}", timeout=6)
                    e = (r.json() or {}).get("event", {}) if r.status_code == 200 else {}
                    if e:
                        start_time = None
                        try:
                            rm = _rq.get("https://api.elections.kalshi.com/trade-api/v2/markets",
                                         params={"event_ticker": ev, "limit": 1}, timeout=4)
                            if rm.status_code == 200:
                                mkts = (rm.json() or {}).get("markets", [])
                                if mkts:
                                    start_time = mkts[0].get("expected_expiration_time") or mkts[0].get("close_time")
                        except Exception:
                            pass
                        info = {"title": e.get("title") or e.get("sub_title"), "start": start_time, "status": None,
                                "extra": (e.get("product_metadata") or {}).get("competition", "")}
            except Exception:
                info = None
            hit = (now, info)
            with _game_info_cache_lock:
                if len(_game_info_cache) >= _GAME_INFO_CACHE_MAX:
                    expired = [k for k, v in _game_info_cache.items() if now - v[0] > _GAME_INFO_CACHE_TTL]
                    for k in expired:
                        _game_info_cache.pop(k, None)
                    while len(_game_info_cache) >= _GAME_INFO_CACHE_MAX:
                        _game_info_cache.pop(next(iter(_game_info_cache)), None)
                _game_info_cache.pop(ev, None)
                _game_info_cache[ev] = hit
        if hit[1]:
            out[mt] = hit[1]
    return {"games": out}


from backend.routes.sports import router as sports_router

app.include_router(sports_router)
from backend.routes.admin import router as guest_admin_router

app.include_router(guest_admin_router)
from backend.routes.scalp import router as scalp_router

app.include_router(scalp_router)
from backend.routes.ui import router as ui_router

app.include_router(ui_router)
# Quant Lab & Credit routers disabled (phased out)
from backend.push_service import router as push_router
app.include_router(push_router)


# Duplicate /sw.js removed (canonical route defined below with full cache headers)



# Allowed CORS origins
allowed_origins_env = os.environ.get("ALLOWED_ORIGINS", "").strip()
allowed_origins = [o.strip() for o in allowed_origins_env.split(",") if o.strip()]
if not allowed_origins:
    allowed_origins = [
        "http://localhost:8058",
        "http://127.0.0.1:8058",
        "http://localhost:8056",
        "http://127.0.0.1:8056",
        "http://localhost:8055",
        "http://127.0.0.1:8055",
        "capacitor://localhost",
        "https://localhost",
        "https://shadowtradeai.com",
        "https://www.shadowtradeai.com",
        "capacitor://localhost",
        "ionic://localhost",
    ]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-API-Token", "Accept"],
    expose_headers=["X-Refreshed-Token"],
)

# ── Unified Pure-ASGI Edge Middleware (S10) ───────────────────────────
# Replaces 5 stacked BaseHTTPMiddleware layers (Security, Guest, CSRF,
# Legacy JWT Refresh, PWA Cache-Control) with a single zero-buffering ASGI pass.
from backend.guest_manager import is_valid_guest

_TRUSTED_ORIGINS = {o.lower().rstrip("/") for o in allowed_origins} | {
    "capacitor://localhost", "ionic://localhost", "https://localhost",
    "https://shadowtradeai.com",
    "https://www.shadowtradeai.com",
    "http://localhost",
}


def _parse_cookie_value(cookie_hdr: str, name: str) -> str:
    if not cookie_hdr:
        return ""
    prefix = f"{name}="
    for part in cookie_hdr.split(";"):
        s = part.strip()
        if s.startswith(prefix):
            return s[len(prefix):].strip().strip('"')
    return ""


class UnifiedEdgeMiddleware:
    """Pure ASGI middleware combining rate limiting, guest routing, CSRF defense,
    conditional legacy JWT refresh, security headers, and PWA freshness headers."""

    def __init__(self, asgi_app):
        self.app = asgi_app
        self.rate_limit_records = OrderedDict()
        self.auth_rate_records = OrderedDict()
        self.exec_rate_records = OrderedDict()

    @staticmethod
    def _prune_and_touch(store: OrderedDict, key: str, now: float, window: float) -> list:
        while len(store) >= _RATE_LIMIT_MAX_IPS and key not in store:
            store.popitem(last=False)
        cutoff = now - window
        recent = [t for t in store.get(key, ()) if t > cutoff]
        store[key] = recent
        store.move_to_end(key)
        return recent

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        method = (scope.get("method") or "GET").upper()
        path = scope.get("path") or "/"
        raw_headers = scope.get("headers") or []
        hdrs = {}
        for k, v in raw_headers:
            kl = k.decode("latin-1").lower()
            if kl not in hdrs:
                hdrs[kl] = v.decode("latin-1")

        # 1. Guest query extraction (?guest=...)
        state = scope.setdefault("state", {})
        qs_bytes = scope.get("query_string") or b""
        if b"guest=" in qs_bytes:
            qs = _edge_parse_qs(qs_bytes.decode("latin-1", errors="ignore"))
            guest_id = (qs.get("guest") or [None])[0]
            if guest_id:
                if not guest_id.isdigit():
                    if not is_valid_guest(guest_id):
                        resp = JSONResponse({"error": "Invalid guest token"}, status_code=401)
                        await resp(scope, receive, send)
                        return
                    state["guest_id"] = guest_id
                else:
                    state["guest_id"] = None
                    state["target_user_id"] = int(guest_id)
            else:
                state["guest_id"] = None
        else:
            state["guest_id"] = None

        # 2. Cross-site request protection (CSRF)
        if method not in _SAFE_METHODS:
            source = hdrs.get("origin") or ""
            if not source:
                ref = hdrs.get("referer") or ""
                if ref:
                    parts = _edge_urlsplit(ref)
                    source = f"{parts.scheme}://{parts.netloc}" if parts.netloc else "null"
            if source:
                source = source.strip().lower().rstrip("/")
                source_host = _edge_urlsplit(source).netloc
                request_host = (hdrs.get("host") or "").lower()
                if source not in _TRUSTED_ORIGINS and not (source_host and source_host == request_host):
                    logger.warning(f"[Security] Blocked cross-site {method} {path} from {source}")
                    resp = JSONResponse({"detail": "Cross-site request blocked."}, status_code=403)
                    await resp(scope, receive, send)
                    return

        # 3. API rate limiting (single event-loop thread -> no asyncio.Lock contention needed)
        now = time.time()
        if path.startswith("/api/"):
            xff = hdrs.get("x-forwarded-for")
            client_ip = (
                hdrs.get("cf-connecting-ip")
                or hdrs.get("x-real-ip")
                or (xff.split(",")[0].strip() if xff else None)
                or (scope.get("client")[0] if scope.get("client") else "unknown")
            )
            if method == "POST" and ("/auth/login" in path or "/auth/register" in path):
                recent = self._prune_and_touch(self.auth_rate_records, client_ip, now, 60.0)
                if len(recent) >= 30:
                    resp = JSONResponse(status_code=429, content={"detail": "Too many authentication attempts. Please wait 60s."})
                    await resp(scope, receive, send)
                    return
                recent.append(now)
            elif method == "POST" and path.endswith("/execute"):
                recent = self._prune_and_touch(self.exec_rate_records, client_ip, now, 10.0)
                if len(recent) >= 20:
                    resp = JSONResponse(status_code=429, content={"detail": "Execution rate limit exceeded (duplicate burst guard)."})
                    await resp(scope, receive, send)
                    return
                recent.append(now)

            is_polling = method == "GET" and (
                "/dashboard_stats" in path
                or "/chart" in path
                or "/kalshi" in path
                or "/live/poll" in path
            )
            if not is_polling:
                recent = self._prune_and_touch(self.rate_limit_records, client_ip, now, 60.0)
                if len(recent) >= 5000:
                    resp = JSONResponse(status_code=429, content={"detail": "Rate Limit Exceeded. Please slow down."})
                    await resp(scope, receive, send)
                    return
                recent.append(now)

        # 4. Conditional legacy JWT refresh (S10: completely skipped once legacy grace window has expired)
        refreshed_token = None
        if not path.endswith("/logout"):
            try:
                from backend.auth.security import ALLOW_LEGACY_DEFAULT_JWT, LEGACY_JWT_ACCEPT_UNTIL
                if ALLOW_LEGACY_DEFAULT_JWT and LEGACY_JWT_ACCEPT_UNTIL and now < LEGACY_JWT_ACCEPT_UNTIL:
                    auth_header = hdrs.get("authorization") or ""
                    token = auth_header[7:].strip() if auth_header.startswith("Bearer ") else ""
                    if not token or token in ("null", "undefined", "None"):
                        token = _parse_cookie_value(hdrs.get("cookie") or "", "saas_token")
                    if token:
                        from backend.auth.security import create_jwt_token, decode_jwt_token
                        payload = decode_jwt_token(token)
                        if payload and payload.get("_legacy") and payload.get("user_id") is not None:
                            refreshed_token = create_jwt_token(payload["user_id"], payload.get("username", ""))
            except Exception as e:
                logger.debug(f"[Auth] Legacy token refresh skipped: {e}")

        is_https = (scope.get("scheme") == "https" or (hdrs.get("x-forwarded-proto") or "").lower() == "https")
        path_lower = path.lower()
        need_pwa_nocache = (path_lower.endswith(_NO_CACHE_EXTS) or path_lower == "/") and not path_lower.startswith("/api/")

        async def send_with_headers(message):
            if message.get("type") == "http.response.start":
                headers = list(message.get("headers") or [])
                existing_keys = {k.lower() for k, _ in headers}
                if b"content-security-policy" not in existing_keys:
                    headers.append((b"content-security-policy", _CSP_HEADER_BYTES))
                if b"x-content-type-options" not in existing_keys:
                    headers.append((b"x-content-type-options", b"nosniff"))
                if b"x-frame-options" not in existing_keys:
                    headers.append((b"x-frame-options", b"DENY"))
                if is_https and b"strict-transport-security" not in existing_keys:
                    headers.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
                if need_pwa_nocache:
                    headers = [(k, v) for k, v in headers if k.lower() not in (b"cache-control", b"pragma", b"expires")]
                    headers.append((b"cache-control", b"no-cache, no-store, must-revalidate, max-age=0"))
                    headers.append((b"pragma", b"no-cache"))
                    headers.append((b"expires", b"0"))
                if refreshed_token:
                    headers.append((b"x-refreshed-token", refreshed_token.encode("latin-1")))
                    sec_attr = "; Secure" if is_https else ""
                    cookie_val = f"saas_token={refreshed_token}; Max-Age={60 * 60 * 24 * 90}; Path=/; SameSite=lax; HttpOnly{sec_attr}"
                    headers.append((b"set-cookie", cookie_val.encode("latin-1")))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


SecurityMiddleware = UnifiedEdgeMiddleware
GuestMiddleware = UnifiedEdgeMiddleware
app.add_middleware(UnifiedEdgeMiddleware)

# Sports model singletons now live in backend/routes/sports.py (the routes that use them).

STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")






























# =====================================================================
# AUTONOMOUS KALSHI TRADING REST ENDPOINTS
# =====================================================================











def _retrain_ml_engines(data: dict):
    data.get("tradingStyle", "SNIPER")
    # Update settings for all active engine styles
    for st in ["SNIPER", "MOMENTUM_SURFER", "AMBUSH", "CHOP"]:
        eng = get_ml_engine(trading_style=st)
        eng.apply_settings(data)
        
        # Force retraining using historical candles in the background
        try:
            from backend.btc.data_fetcher import fetch_15m_candles_history
            hist_df = fetch_15m_candles_history(days=60)
            if hist_df is not None and not hist_df.empty:
                df_ind = add_all_indicators(hist_df)
                eng.self_train_on_historical_market(df_ind)
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
            logger.warning(f"Failed to self-train: {e}")












# ── Scalp Engine Endpoints ────────────────────────────────────────────






# ── Guest Admin Endpoints ─────────────────────────────────────────────




# ── Guest Identity Endpoint ───────────────────────────────────────────




# =====================================================================
# BACKGROUND AUTO-TRADER TASK & WATCHDOG
# =====================================================================
_last_autotrader_heartbeat = time.time()





# =====================================================================
# FOREX ROUTES & INTEGRATION
# =====================================================================



_IN_PROCESS_WORKER_STARTED = False

def start_background_tasks():
    global _IN_PROCESS_WORKER_STARTED
    try:
        import torch
        torch.set_num_threads(2)
    except Exception:
        pass
    if os.environ.get("IN_PROCESS_WORKER", "1").strip().lower() in ("0", "false", "no"):
        return
    if _IN_PROCESS_WORKER_STARTED:
        return
    try:
        from backend.database.models import CrossProcessLock
        _probe_lock = CrossProcessLock("worker_singleton", timeout=0.0)
        if not _probe_lock.acquire(blocking=False):
            logger.info("[Startup] External worker already holds worker_singleton lock; skipping duplicate in-process worker.")
            return
        _probe_lock.release()
    except Exception as _lock_probe_err:
        logger.debug(f"[Startup] worker_singleton probe check skipped: {_lock_probe_err}")
    _IN_PROCESS_WORKER_STARTED = True
    def _run_in_process_worker():
        try:
            from backend.worker import run_worker
            run_worker()
        except Exception as e:
            logger.error(f"[Startup] In-process worker error: {e}")
    import threading as _w_th
    _w_th.Thread(target=_run_in_process_worker, daemon=True, name="InProcessWorker").start()
    logger.info("[Startup] Unified in-process background worker started (sharing MarketCache & ML models).")

# Mount static directory and route index

@app.api_route("/sw.js", methods=["GET", "HEAD"])
@app.api_route("/static/sw.js", methods=["GET", "HEAD"])
def serve_service_worker():
    sw_path = os.path.join(STATIC_DIR, "sw.js")
    if os.path.exists(sw_path):
        return FileResponse(
            sw_path,
            media_type="application/javascript",
            headers={
                "Service-Worker-Allowed": "/",
                "Cache-Control": "no-cache, no-store, must-revalidate",
            },
        )
    raise HTTPException(status_code=404, detail="Service worker not found")

if os.path.exists(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    
    # Mount subdirectories at root to support relative paths (./assets, ./js) for PWA/Capacitor parity
    for sub in ["assets", "js", "css"]:
        sub_dir = os.path.join(STATIC_DIR, sub)
        if os.path.exists(sub_dir):
            app.mount(f"/{sub}", StaticFiles(directory=sub_dir), name=sub)

from backend.database.models import DATA_DIR as _USERS_DATA_DIR
from urllib.parse import parse_qs
from urllib.parse import urlsplit
from backend.btc.ml_engine import get_ml_engine
from backend.auth.routes import PROFILE_PIC_TYPES

PROFILES_DIR = os.path.join(_USERS_DATA_DIR, "profiles")
os.makedirs(PROFILES_DIR, exist_ok=True)


@app.get("/profiles/{filename}")
def serve_profile_picture(filename: str):
    """Serve uploaded profile pictures as images only (never as HTML/SVG/script)."""
    name = os.path.basename(filename)
    ext = os.path.splitext(name)[1].lower()
    path = os.path.join(PROFILES_DIR, name)
    if ext not in PROFILE_PIC_TYPES or not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(path, media_type=PROFILE_PIC_TYPES[ext], headers={
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'",
        "Cache-Control": "public, max-age=300",
    })


















