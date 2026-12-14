import logging
import os
from typing import Optional

from fastapi import Header, HTTPException, Request

logger = logging.getLogger(__name__)

STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "static")

_LAN_PREFIXES = ("192.168.", "10.", "fe80:")
_LOOPBACK = ("127.0.0.1", "localhost", "::1", "testclient")


def _get_guest_id(request: Request) -> Optional[str]:
    gid = getattr(request.state, "guest_id", None)
    if gid:
        return gid
    if getattr(request.state, "is_owner", False) or caller_has_owner_access(request):
        return None
    uid = getattr(request.state, "user_id", None)
    if uid and not getattr(request.state, "is_owner", False):
        return str(uid)
    return None


def _is_local_client(request) -> bool:
    headers = getattr(request, "headers", None)
    if headers:
        # Strictly reject requests arriving through reverse proxies or tunnels (Cloudflare, ngrok, etc.)
        # so external internet traffic can NEVER bypass authentication to claim owner access.
        proxy_headers = (
            "x-forwarded-for",
            "cf-connecting-ip",
            "cf-ray",
            "x-real-ip",
            "x-forwarded-proto",
            "x-forwarded-host",
            "cf-visitor",
        )
        try:
            for k in headers:
                if str(k).strip().lower() in proxy_headers:
                    return False
        except (TypeError, Exception):
            pass
        try:
            if hasattr(headers, "get"):
                for ph in proxy_headers:
                    val = headers.get(ph)
                    if isinstance(val, (str, bytes)) and val:
                        return False
        except Exception:
            pass
    client = getattr(request, "client", None)
    host = getattr(client, "host", "") if client else ""
    return host in _LOOPBACK or any(host.startswith(p) for p in _LAN_PREFIXES)


def _extract_jwt(request: Request) -> Optional[str]:
    auth_header = request.headers.get("Authorization") or ""
    if auth_header.startswith("Bearer ") and len(auth_header) > 7:
        candidate = auth_header.split(" ", 1)[1].strip()
        if candidate and candidate not in ("null", "undefined", "None"):
            return candidate
    return request.cookies.get("saas_token") or None


def is_owner_request(request: Request, x_api_token: Optional[str] = None) -> bool:
    """Owner = on this PC / home network, or presenting the master API token."""
    from backend.auth.security import is_valid_master_token
    if _is_local_client(request):
        return True
    token = x_api_token or request.headers.get("X-API-Token") or request.headers.get("x-api-token")
    if token and str(token).strip() in ("null", "undefined", "None"):
        token = None
    return is_valid_master_token(token)


def require_auth(
    request: Request,
    x_api_token: Optional[str] = Header(None, alias="X-API-Token")
):
    """Allow a valid SaaS login (JWT), a local/LAN client, or the master API token."""
    token = _extract_jwt(request)
    if token:
        try:
            from backend.auth.security import decode_jwt_token
            payload = decode_jwt_token(token)
            if payload:
                from backend.database.models import get_user_by_id, is_owner_account
                user = get_user_by_id(payload.get("user_id"))
                if user and not user.get("is_active", 1):
                    raise HTTPException(status_code=403, detail="This account has been disabled.")
                if not user and payload.get("user_id") is not None:
                    raise HTTPException(status_code=401, detail="Account no longer exists.")
                if user:
                    request.state.user_id = payload.get("user_id")
                    if is_owner_account(user) or user.get("role") == "admin":
                        request.state.is_owner = True
                    return
        except HTTPException:
            raise
        except Exception as e:
            logger.warning(f"Failed to decode SaaS JWT: {e}")

    # Guest links (?guest=<token>) are validated by GuestMiddleware; they only
    # ever reach isolated PAPER guest executors and must never be promoted to owner on LAN/loopback.
    if getattr(request.state, "guest_id", None):
        return
    if is_owner_request(request, x_api_token):
        request.state.is_owner = True
        return
    if _get_guest_id(request):
        return
    raise HTTPException(status_code=401, detail="Login required.")


def _user_is_admin(user_id) -> bool:
    if not user_id:
        return False
    try:
        from backend.database.models import get_user_by_id, is_owner_account
        user = get_user_by_id(user_id)
    except Exception as e:
        logger.warning(f"Role lookup failed for user {user_id}: {e}")
        return False
    return bool(user) and bool(user.get("is_active", 1)) and (user.get("role") == "admin" or is_owner_account(user))


def caller_has_owner_access(request: Request) -> bool:
    """True for the owner (local/LAN/master token without a guest or non-owner user session)
    or a logged-in admin account."""
    if getattr(request.state, "guest_id", None):
        return False
    uid = getattr(request.state, "user_id", None)
    if uid is not None:
        return bool(getattr(request.state, "is_owner", False)) or _user_is_admin(uid)
    if getattr(request.state, "is_owner", False) or is_owner_request(request):
        return True
    return False


def is_strict_owner(request: Request) -> bool:
    """True only for the owner (local/LAN/master token without a non-owner user or guest session)
    or an authenticated owner/admin user."""
    if getattr(request.state, "guest_id", None):
        return False
    uid = getattr(request.state, "user_id", None)
    if uid is not None:
        return bool(getattr(request.state, "is_owner", False)) or _user_is_admin(uid)
    return bool(getattr(request.state, "is_owner", False)) or is_owner_request(request)


def require_owner(request: Request):
    """Owner-only operations (the main bot, guests, scalp engine).
    Must be listed after require_auth so request.state is populated."""
    if _get_guest_id(request):
        raise HTTPException(status_code=403, detail="This operation is not available in guest mode.")
    if is_strict_owner(request):
        return
    raise HTTPException(status_code=403, detail="Owner access required")


def require_bot_control(request: Request):
    """For /api/engine/* endpoints that act on the main (owner) bot when the
    caller is not a guest. Guests and regular SaaS users are routed to their own
    isolated executor by crypto endpoints; global Forex pairs are strictly owner-only.
    Must follow require_auth in the dependency list."""
    asset_param = str((getattr(request, "path_params", None) or {}).get("asset", "")).upper().strip()
    if asset_param:
        try:
            from backend.forex.fetcher import ACTIVE_PAIRS
            if asset_param in ACTIVE_PAIRS:
                if not is_strict_owner(request):
                    raise HTTPException(status_code=403, detail="Forex trading controls are restricted to the account owner.")
                return
        except HTTPException:
            raise
        except Exception:
            pass
    if _get_guest_id(request):
        return
    if is_strict_owner(request):
        return
    if getattr(request.state, "user_id", None):
        return
    raise HTTPException(status_code=403, detail="This control is only available to the account owner.")

