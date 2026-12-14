"""
Credit Universe API Router for ShadowAI Trader.
Provides endpoints for credit scores, CFPB watchdog tracking,
raw report synchronization, and live Credit Karma / Experian browser sync.
Strict owner/admin gating enforced.
"""

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from typing import Dict, Any, Optional

from backend.auth.dependencies import require_auth, caller_has_owner_access, require_owner
from backend.services.credit_service import get_credit_dashboard_data, parse_and_sync_credit_data
from backend.services.credit_live_sync import sync_credit_karma_headless
from backend.services.experian_live_sync import sync_experian_headless
from backend.services.credit_dispute_templates import get_dispute_package, calculate_god_tier_simulation, DISPUTE_PACKAGES

router = APIRouter(prefix="/api/credit", tags=["Credit Universe"])

def verify_owner_access(request: Request, _auth=Depends(require_auth)) -> Dict[str, Any]:
    """Strictly restrict access to owner 'Vill3.G' or admin account."""
    if not caller_has_owner_access(request):
        raise HTTPException(
            status_code=403,
            detail="Unauthorized: The Credit Universe is restricted exclusively to the primary administrator."
        )
    
    uid = getattr(request.state, "user_id", 7)
    return {"id": uid or 7, "username": "Vill3.G", "role": "admin"}

@router.get("/dashboard")
def get_dashboard(current_user: dict = Depends(verify_owner_access)) -> Dict[str, Any]:
    """Fetch all credit dashboard metrics, scores, disputes, and tradelines."""
    return get_credit_dashboard_data(user_id=current_user["id"])

@router.post("/sync")
def sync_reports(
    folder_path: Optional[str] = Query(None),
    current_user: dict = Depends(verify_owner_access)
) -> Dict[str, Any]:
    """Synchronize disclosures from the credit repair folder."""
    if folder_path:
        return parse_and_sync_credit_data(user_id=current_user["id"], folder_path=folder_path)
    return parse_and_sync_credit_data(user_id=current_user["id"])

@router.post("/live-sync")
async def live_sync(
    provider: str = Query("credit_karma", pattern="^(credit_karma|experian|all)$"),
    current_user: dict = Depends(verify_owner_access)
) -> Dict[str, Any]:
    """Trigger live headless synchronization against Credit Karma and/or Experian."""
    results = {}
    
    if provider in ["credit_karma", "all"]:
        try:
            results["credit_karma"] = await sync_credit_karma_headless(user_id=current_user["id"])
        except Exception as e:
            results["credit_karma"] = {"status": "error", "message": str(e)}
        
    if provider in ["experian", "all"]:
        try:
            results["experian"] = await sync_experian_headless(user_id=current_user["id"])
        except Exception as e:
            results["experian"] = {"status": "error", "message": str(e)}
        
    dashboard = get_credit_dashboard_data(user_id=current_user["id"])
    return {
        "status": "success",
        "provider": provider,
        "results": results,
        "dashboard": dashboard
    }

@router.get("/disputes/{creditor_key}")
def get_dispute_details(
    creditor_key: str,
    current_user: dict = Depends(verify_owner_access)
) -> Dict[str, Any]:
    """Retrieve formal CFPB and 609 letter templates for a creditor."""
    pkg = get_dispute_package(creditor_key)
    if not pkg:
        raise HTTPException(status_code=404, detail=f"Dispute package for '{creditor_key}' not found.")
    return {"status": "success", "package": pkg}

@router.post("/simulation")
def simulate_god_tier(
    payload: Dict[str, Any],
    current_user: dict = Depends(verify_owner_access)
) -> Dict[str, Any]:
    """Simulate multi-step score progression towards God-Tier 800+."""
    base_scores = payload.get("base_scores", {})
    if not base_scores:
        dash = get_credit_dashboard_data(user_id=current_user["id"])
        scores_raw = dash.get("scores", {})
        if isinstance(scores_raw, dict):
            base_scores = scores_raw
        elif isinstance(scores_raw, list):
            base_scores = {s["bureau"]: s["score"] for s in scores_raw if "bureau" in s}
        else:
            base_scores = {"Equifax": 556, "Experian": 507, "TransUnion": 561}
    
    return calculate_god_tier_simulation(
        base_scores=base_scores,
        remove_midland=payload.get("remove_midland", True),
        correct_kikoff=payload.get("correct_kikoff", True),
        remove_jefferson=payload.get("remove_jefferson", True),
        remove_kashable=payload.get("remove_kashable", False),
        lock_utilization_1pct=payload.get("lock_utilization_1pct", True),
        add_authorized_user=payload.get("add_authorized_user", True)
    )



from backend.services.credit_advanced_features import (
    get_settlement_recommendations,
    get_usps_certified_tracking,
    get_au_and_builders,
    get_audit_diff,
    SETTLEMENT_TARGETS
)

@router.get("/settlements")
def get_settlements(current_user: dict = Depends(verify_owner_access)) -> Dict[str, Any]:
    """Retrieve Pay-for-Delete calculation targets and templates."""
    return {"status": "success", "data": get_settlement_recommendations()}

@router.get("/usps-tracking")
def get_tracking(current_user: dict = Depends(verify_owner_access)) -> Dict[str, Any]:
    """Retrieve USPS certified mail tracking for 30-day statutory watchdog."""
    return {"status": "success", "data": get_usps_certified_tracking()}

@router.get("/tradeline-builder")
def get_tradelines(current_user: dict = Depends(verify_owner_access)) -> Dict[str, Any]:
    """Retrieve AU tradeline recommendations and primary builders."""
    return {"status": "success", "data": get_au_and_builders()}

@router.get("/audit-diff")
def get_diff(current_user: dict = Depends(verify_owner_access)) -> Dict[str, Any]:
    """Retrieve historical report changes and score movements."""
    return {"status": "success", "data": get_audit_diff()}
