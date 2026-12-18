import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from typing import Optional
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

# Main imports
from backend.auth.dependencies import require_auth, require_owner
from backend.btc.scalp_engine import get_scalp_engine
from backend.core.registry import SUPPORTED_ASSETS
from backend.forex.auto_executor import ACTIVE_PAIRS


class ScalpConfigUpdate(BaseModel):
    """P0-17 fix: aligns with ScalpEngine config schema (all fields optional for PATCH)."""
    enabled: Optional[bool] = None
    mode: Optional[str] = Field(None, pattern="^(PAPER|LIVE)$")
    price_move_threshold: Optional[float] = Field(None, ge=0.01, le=10.0)
    profit_target: Optional[float] = Field(None, ge=0.01, le=50.0)
    loss_target: Optional[float] = Field(None, ge=0.01, le=50.0)
    take_profit_atr: Optional[float] = Field(None, ge=0.1, le=20.0)
    max_contracts: Optional[int] = Field(None, ge=1, le=500)
    max_trades_per_interval: Optional[int] = Field(None, ge=1, le=50)
    interval_seconds: Optional[int] = Field(None, ge=60, le=86400)
    trade_cooldown_seconds: Optional[int] = Field(None, ge=1, le=3600)
    rolling_window_seconds: Optional[int] = Field(None, ge=5, le=3600)
    minimum_conviction: Optional[str] = Field(None, pattern="^(A\\+|A|B\\+|B|C|D)$")
    # Backward-compatible optional aliases
    max_risk_dollars: Optional[float] = None
    target_profit_dollars: Optional[float] = None
    max_open_positions: Optional[int] = None
    entry_confidence_threshold: Optional[float] = None
    tick_interval_ms: Optional[int] = None




def _validate_asset(request: Request):
    """Reject unknown /{asset} path values with 404 instead of a 500."""
    asset = str(request.path_params.get("asset", "") or "").upper().strip()
    if asset and asset not in SUPPORTED_ASSETS and asset not in ACTIVE_PAIRS:
        raise HTTPException(status_code=404, detail=f"Unknown asset '{asset}'")

router = APIRouter(dependencies=[Depends(_validate_asset)])

@router.post("/api/engine/{asset}/scalp/start", dependencies=[Depends(require_auth), Depends(require_owner)])
def api_btc_scalp_start(asset: str):
    """Start the scalp engine background monitor."""
    get_scalp_engine(asset).start()
    return JSONResponse({"status": "scalp engine started"})

@router.post("/api/engine/{asset}/scalp/stop", dependencies=[Depends(require_auth), Depends(require_owner)])
def api_btc_scalp_stop(asset: str):
    """Stop the scalp engine background monitor."""
    get_scalp_engine(asset).stop()
    return JSONResponse({"status": "scalp engine stopped"})

@router.get("/api/engine/{asset}/scalp/config", dependencies=[Depends(require_auth), Depends(require_owner)])
def api_btc_scalp_config(asset: str):
    """Get current scalp engine configuration."""
    return JSONResponse(get_scalp_engine(asset).load_config())

@router.get("/api/engine/{asset}/scalp/status", dependencies=[Depends(require_auth), Depends(require_owner)])
def api_btc_scalp_status(asset: str):
    """Get current scalp engine runtime status and monitored positions."""
    return JSONResponse(get_scalp_engine(asset).get_status())

@router.patch("/api/engine/{asset}/scalp/config", dependencies=[Depends(require_auth), Depends(require_owner)])
def api_btc_scalp_config_update(asset: str, config: ScalpConfigUpdate):
    """Update scalp engine configuration with validated input."""
    body = config.model_dump(exclude_none=True)
    if not body:
        raise HTTPException(status_code=400, detail="No valid configuration fields provided")
    get_scalp_engine(asset).save_config(body)
    return JSONResponse({"status": "config updated", "config": get_scalp_engine(asset).load_config()})
