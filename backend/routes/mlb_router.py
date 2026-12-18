from fastapi import APIRouter, Request, Query, Depends
from typing import Optional
from backend.auth.dependencies import require_auth
from backend.routes.engine_sports import api_sports_events, api_sports_predict, api_sports_execute, api_sports_trade_manual

router = APIRouter(prefix="/api/engine/MLB")


@router.get("/events", dependencies=[Depends(require_auth)])
def get_mlb_events(request: Request, league: Optional[str] = None, filter: Optional[str] = None):
    return api_sports_events(sport="MLB", league=league, filter=filter, request=request)


@router.get("/predict", dependencies=[Depends(require_auth)])
def get_mlb_predict(
    request: Request,
    event_ticker: str = Query(...),
    execute: bool = Query(False),
    min_confidence: Optional[float] = Query(None),
    min_edge: Optional[float] = Query(None),
    user_id: Optional[int] = Query(None),
    title: Optional[str] = Query(None),
    trade_size: Optional[float] = Query(None),
    side: Optional[str] = Query(None),
):
    return api_sports_predict(
        event_ticker=event_ticker,
        execute=execute,
        min_confidence=min_confidence,
        min_edge=min_edge,
        user_id=user_id,
        title=title,
        sport="MLB",
        trade_size=trade_size,
        side=side,
        request=request,
    )


@router.post("/execute", dependencies=[Depends(require_auth)])
def post_mlb_execute(
    request: Request,
    event_ticker: str = Query(...),
    min_confidence: Optional[float] = Query(None),
    min_edge: Optional[float] = Query(None),
    user_id: Optional[int] = Query(None),
    title: Optional[str] = Query(None),
    manual_team: Optional[str] = Query(None),
    trade_size: Optional[float] = Query(None),
    side: Optional[str] = Query(None),
):
    return api_sports_execute(
        event_ticker=event_ticker,
        min_confidence=min_confidence,
        min_edge=min_edge,
        user_id=user_id,
        title=title,
        sport="MLB",
        manual_team=manual_team,
        trade_size=trade_size,
        side=side,
        request=request,
    )


@router.post("/trade/manual", dependencies=[Depends(require_auth)])
async def post_mlb_trade_manual(
    request: Request,
    event_ticker: Optional[str] = Query(None),
    ticker: Optional[str] = Query(None),
    market_ticker: Optional[str] = Query(None),
    side: Optional[str] = Query("YES"),
    direction: Optional[str] = Query(None),
    manual_team: Optional[str] = Query(None),
    team: Optional[str] = Query(None),
    trade_size: Optional[float] = Query(None),
    amount_dollars: Optional[float] = Query(None),
    user_id: Optional[int] = Query(None),
):
    return await api_sports_trade_manual(
        event_ticker=event_ticker, ticker=ticker, market_ticker=market_ticker,
        side=side, direction=direction, manual_team=manual_team, team=team,
        sport="MLB", trade_size=trade_size, amount_dollars=amount_dollars,
        user_id=user_id, request=request
    )
