import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)

# Main imports
from backend.auth.dependencies import (_get_guest_id, require_auth,
                                       require_owner)
from backend.guest_manager import (_load_registry, create_guest, delete_guest,
                                   list_guests)

router = APIRouter()

@router.post("/api/admin/guests/create", dependencies=[Depends(require_auth), Depends(require_owner)])
async def api_admin_guest_create(request: Request):
    """Create a new guest session. Returns the guest_id and shareable URL."""

    try:
        body = await request.json()
    except (json.JSONDecodeError, ValueError) as e:
        logger.warning(f"Failed to parse guest create request: {e}")
        body = {}
    label = body.get("label", "")
    guest = create_guest(label=label)
    # Build a shareable URL
    host = request.headers.get("host", "localhost:8056")
    scheme = "https" if "https" in str(request.url) else "http"
    guest["guest_url"] = f"{scheme}://{host}/?guest={guest['guest_id']}"
    return JSONResponse(guest)

@router.get("/api/admin/guests", dependencies=[Depends(require_auth), Depends(require_owner)])
def api_admin_guest_list():
    """List all guest sessions with balance and trade stats."""

    return JSONResponse({"guests": list_guests()})

@router.delete("/api/admin/guests/{guest_id}", dependencies=[Depends(require_auth), Depends(require_owner)])
def api_admin_guest_delete(guest_id: str):
    """Delete a guest and all their data."""

    success = delete_guest(guest_id)
    if not success:
        raise HTTPException(status_code=404, detail="Guest not found")
    return JSONResponse({"status": "deleted", "guest_id": guest_id})

@router.get("/api/guest/me")
def api_guest_me(request: Request):
    """Returns the current guest identity, or null if not a guest."""
    guest_id = _get_guest_id(request)
    if not guest_id:
        return JSONResponse({"is_guest": False})

    registry = _load_registry()
    meta = registry.get(guest_id, {})
    return JSONResponse({
        "is_guest": True,
        "guest_id": guest_id,
        "label": meta.get("label", ""),
    })


@router.get("/api/admin/gemini/audit", dependencies=[Depends(require_auth), Depends(require_owner)])
def api_admin_gemini_audit():
    """Returns real-time Gemini API calls, token counts, costs, and audit logs."""
    try:
        from backend.btc.gemini_audit import get_audit_summary, DB_PATH
        import sqlite3
        summary = get_audit_summary()
        conn = sqlite3.connect(DB_PATH, timeout=5.0)
        try:
            cur = conn.cursor()
            cur.execute("SELECT id, timestamp, model, caller_module, asset, interval_id, input_tokens, output_tokens, cost_usd, latency_sec, status_code, decision, confidence, raw_response_snippet FROM gemini_audit_log ORDER BY id DESC LIMIT 50")
            cols = ["id", "timestamp", "model", "caller_module", "asset", "interval_id", "input_tokens", "output_tokens", "cost_usd", "latency_sec", "status_code", "decision", "confidence", "snippet"]
            recent = [dict(zip(cols, r)) for r in cur.fetchall()]
        finally:
            conn.close()
        summary["recent_calls"] = recent
        return {"status": "ok", "audit": summary}
    except Exception as e:
        return {"status": "error", "message": str(e)}

# gemini-keycheck: owner-only diagnostic. Re-reads keys from env/.env at call time, sends one tiny prompt per key
# to the cheapest model, and returns only status codes and scrubbed error text. Never returns a key.
@router.get("/api/admin/gemini/keycheck", dependencies=[Depends(require_auth), Depends(require_owner)])
def api_admin_gemini_keycheck(model: str = "gemini-3.1-flash-lite"):
    import requests
    from backend.btc.gemini_15m_gate import _load_env_gemini_keys
    keys = _load_env_gemini_keys()
    out = {"keys_found": len(keys), "model": model, "results": []}
    for i, k in enumerate(keys):
        def scrub(t, _key=k):
            return str(t or "").replace(_key, "***")[:300]
        r = {"key_index": i + 1}
        try:
            lm = requests.get("https://generativelanguage.googleapis.com/v1beta/models", params={"key": k}, timeout=6)
            r["list_models_status"] = lm.status_code
            if lm.status_code != 200:
                r["list_models_error"] = scrub(lm.text)
        except Exception as e:
            r["list_models_status"] = None
            r["list_models_error"] = scrub(f"{type(e).__name__}: {e}")
        try:
            g = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                params={"key": k},
                json={"contents": [{"parts": [{"text": "Reply with the single word OK."}]}],
                      "generationConfig": {"maxOutputTokens": 8, "temperature": 0}},
                timeout=15,
            )
            r["generate_status"] = g.status_code
            if g.status_code == 200:
                try:
                    r["reply"] = scrub(g.json()["candidates"][0]["content"]["parts"][0].get("text", ""))
                except Exception:
                    r["reply"] = scrub(g.text)[:120]
            else:
                r["generate_error"] = scrub(g.text)
        except Exception as e:
            r["generate_status"] = None
            r["generate_error"] = scrub(f"{type(e).__name__}: {e}")
        out["results"].append(r)
    return JSONResponse(out)

# gemini-models: owner-only. Lists the models a working key can call, with token limits from Google's API.
@router.get("/api/admin/gemini/models", dependencies=[Depends(require_auth), Depends(require_owner)])
def api_admin_gemini_models():
    import requests
    from backend.btc.gemini_15m_gate import _load_env_gemini_keys
    for k in _load_env_gemini_keys():
        try:
            items, token = [], None
            for _ in range(5):
                p = {"key": k, "pageSize": 200}
                if token:
                    p["pageToken"] = token
                r = requests.get("https://generativelanguage.googleapis.com/v1beta/models", params=p, timeout=8)
                if r.status_code != 200:
                    break
                j = r.json()
                items += j.get("models", [])
                token = j.get("nextPageToken")
                if not token:
                    break
            if items:
                return JSONResponse({"models": [{
                    "name": m.get("name", "").replace("models/", ""),
                    "display": m.get("displayName"),
                    "input_tokens": m.get("inputTokenLimit"),
                    "output_tokens": m.get("outputTokenLimit"),
                    "thinking": m.get("thinking"),
                    "methods": m.get("supportedGenerationMethods"),
                } for m in items]})
        except Exception:
            continue
    return JSONResponse({"models": [], "error": "no key could list models"})

# gemini-decisioncheck: owner-only. One tiny yes/no call per key to the Gemini Decisions API
# (POST /v1beta/decisions, key in x-goog-api-key header). Returns status and scrubbed errors only.
@router.get("/api/admin/gemini/decisioncheck", dependencies=[Depends(require_auth), Depends(require_owner)])
def api_admin_gemini_decisioncheck(model: str = "gemini-decision-2"):
    import requests
    from backend.btc.gemini_15m_gate import _load_env_gemini_keys
    keys = _load_env_gemini_keys()
    out = {"keys_found": len(keys), "model": model, "results": []}
    body = {"model": model, "input": "The sky is blue.",
            "questions": {"q": {"type": "noul", "instructions": "Is the sky described as blue?"}}}
    for i, k in enumerate(keys):
        r = {"key_index": i + 1}
        try:
            g = requests.post("https://generativelanguage.googleapis.com/v1beta/decisions",
                              headers={"x-goog-api-key": k, "Content-Type": "application/json"}, json=body, timeout=15)
            r["status"] = g.status_code
            txt = str(g.text or "").replace(k, "***")
            if g.status_code == 200:
                try:
                    a = (g.json().get("answers") or {}).get("q") or {}
                    r["yes_prob"] = a.get("noul")
                    r["confidence"] = a.get("confidence")
                except Exception:
                    r["reply"] = txt[:200]
            else:
                r["error"] = txt[:300]
        except Exception as e:
            r["status"] = None
            r["error"] = f"{type(e).__name__}: {str(e).replace(k, '***')}"[:300]
        out["results"].append(r)
    return JSONResponse(out)

# gemini-imgtest: owner-only. Does the Gemini Decisions API accept an image with the question?
# Tries a few plausible input shapes with a tiny PNG and reports which return 200. Key never returned.
@router.get("/api/admin/gemini/imgtest", dependencies=[Depends(require_auth), Depends(require_owner)])
def api_admin_gemini_imgtest(model: str = "gemini-decision-2"):
    import base64, io, requests
    # tiny 8x8 chart-like PNG rendered on the fly (fallback to a 1x1 if PIL missing)
    try:
        from PIL import Image, ImageDraw
        im = Image.new("RGB", (64, 32), "white"); d = ImageDraw.Draw(im)
        d.line([(2, 28), (20, 18), (40, 20), (62, 4)], fill="green", width=2)
        buf = io.BytesIO(); im.save(buf, format="PNG"); b64 = base64.b64encode(buf.getvalue()).decode()
    except Exception:
        b64 = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR4nGNgYGAAAAAEAAHk8e0lAAAAAElFTkSuQmCC")
    from backend.btc.gemini_15m_gate import _load_env_gemini_keys
    keys = _load_env_gemini_keys()
    if not keys:
        return JSONResponse({"error": "no keys"})
    k = keys[0]
    q = {"settles_yes": {"type": "noul", "instructions": "Does the green line in the chart trend upward from left to right?"}}
    txt_block = {"type": "text", "text": "Chart image is attached below."}
    img_variants = {
        "confirmed_format": {"type": "image", "data": b64, "mime_type": "image/png"},
    }
    shapes = {}
    for name, iv in img_variants.items():
        shapes[name] = {"model": model, "input": [txt_block, iv], "questions": q}
    out = {"model": model, "results": {}}
    for name, body in shapes.items():
        try:
            r = requests.post("https://generativelanguage.googleapis.com/v1beta/decisions",
                              headers={"x-goog-api-key": k, "Content-Type": "application/json"}, json=body, timeout=20)
            txt = str(r.text or "").replace(k, "***")
            rec = {"status": r.status_code}
            if r.status_code == 200:
                try:
                    a = (r.json().get("answers") or {}).get("settles_yes") or {}
                    rec["yes_prob"] = a.get("noul"); rec["confidence"] = a.get("confidence")
                except Exception:
                    rec["reply"] = txt[:150]
            else:
                m = __import__("re").search(r'"message":\s*"([^"]{0,200})', txt)
                rec["error"] = m.group(1) if m else txt[:200]
            out["results"][name] = rec
        except Exception as e:
            out["results"][name] = {"status": None, "error": str(e)[:160]}
    return JSONResponse(out)
