"""
Automated Full-Market Screener for US Equities & ETFs
Scans across the entire US equity market to find the highest-expectancy intraday day-trade setups
with one mandate: compounding account growth on the cleanest momentum & volume leaders.

Discovery Sources (queried concurrently with 45s TTL cache):
1. Day Gainers (top intraday momentum leaders)
2. Most Actives (heaviest institutional/retail order flow)
3. Day Losers (steep breakdown Put plays / oversold VWAP reversals)
4. Aggressive Small Caps (high-beta intraday growth runners)
5. Growth Technology Stocks (high-RVOL tech/AI/semi movers)
6. Live Trending US Tickers + 60-ticker cross-sector liquid US market universe fallback

Filters out:
- Micro-cap junk / OTC (< $2.00)
- Illiquid tickers (Volume < 400,000 shares)
- Warrants, foreign share classes, futures, indices ('.', '-', '=', '^', '/', '+')
"""

import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Optional, Any
import requests

logger = logging.getLogger(__name__)

DEFAULT_ANCHORS = ["SPY", "QQQ", "IWM", "NVDA", "TSLA", "AMD"]

# Broad cross-sector liquid US market fallback pool so full-market discovery never starves
BROAD_MARKET_UNIVERSE = [
    # Macro & Leveraged Sector ETFs
    "SPY", "QQQ", "IWM", "DIA", "SMH", "TQQQ", "SQQQ", "SOXL", "ARKK", "XLE", "XLF",
    # Mega-Cap & AI / Semiconductors
    "NVDA", "TSLA", "AAPL", "MSFT", "META", "AMZN", "GOOGL", "AMD", "AVGO", "MU",
    "ARM", "SMCI", "TSM", "MRVL", "ANET", "QCOM", "INTC", "NFLX",
    # High-Beta Cloud, Defense, Space, Quantum & Growth
    "PLTR", "APP", "CRWD", "SNOW", "NET", "PANW", "SHOP", "DDOG", "MDB",
    "RKLB", "LUNR", "IONQ", "RGTI", "SOUN", "ASTS", "OKLO", "ACHR", "JOBY",
    # Crypto-Equity Proxies & Fintech
    "MSTR", "COIN", "MARA", "RIOT", "CLSK", "HOOD", "SOFI", "PYPL", "XYZ", "AFRM",
    # Consumer, EV, Energy & Biotech Movers
    "HIMS", "RIVN", "LCID", "NIO", "CVNA", "GME", "AMC", "BABA", "LLY", "MRNA",
    "CELH", "DKNG", "UBER", "DASH", "XOM", "OXY", "CCJ",
]


class DynamicMarketScreener:
    """Discovers top high-liquidity, high-velocity day-trade candidates across the entire US market."""

    _cache_ts: float = 0.0
    _cached_symbols: List[str] = []
    _cached_metadata: Dict[str, Dict[str, Any]] = {}
    _last_scan_stats: Dict[str, Any] = {
        "discovered_raw_count": 0,
        "qualified_count": 0,
        "returned_count": 0,
        "sources_hit": 0,
        "updated_at": 0.0,
    }
    CACHE_TTL_SECONDS: float = 45.0

    @classmethod
    def get_last_scan_stats(cls) -> Dict[str, Any]:
        return dict(cls._last_scan_stats)

    @classmethod
    def _is_valid_us_ticker(cls, sym: str) -> bool:
        if not sym or len(sym) > 5:
            return False
        if any(c in sym for c in (".", "-", "=", "^", "/", "+", "$")):
            return False
        return sym.isalpha()

    @classmethod
    def _compute_growth_velocity_score(cls, price: float, chg_pct: float, volume: int, scr_id: str) -> float:
        """Scores candidates by intraday movement * log-liquidity for account-growth potential."""
        vol_factor = math.log10(max(volume, 1000))
        dollar_vol = price * volume
        liq_bonus = 1.15 if dollar_vol >= 50_000_000 else (1.05 if dollar_vol >= 10_000_000 else 0.95)
        src_bonus = 1.12 if scr_id in ("day_gainers", "aggressive_small_caps") else 1.0
        return round(abs(chg_pct) * vol_factor * liq_bonus * src_bonus, 3)

    @classmethod
    def discover_in_play_stocks(
        cls,
        min_price: float = 2.0,
        max_price: float = 1500.0,
        min_volume: int = 400_000,
        limit: int = 32,
        force_refresh: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Scans across NYSE/NASDAQ top gainers, actives, losers, small-cap runners,
        growth tech movers, and live trending tickers concurrently.
        """
        now = time.time()
        if not force_refresh and (now - cls._cache_ts) < cls.CACHE_TTL_SECONDS and cls._cached_symbols:
            return [cls._cached_metadata[s] for s in cls._cached_symbols if s in cls._cached_metadata][:limit]

        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        discovered: Dict[str, Dict[str, Any]] = {}
        raw_seen = 0
        sources_hit = 0

        endpoints = [
            ("day_gainers", "🔥 TOP GAINER", 30),
            ("most_actives", "⚡ HIGH VOLUME", 30),
            ("aggressive_small_caps", "🚀 SMALL CAP RUNNER", 25),
            ("growth_technology_stocks", "💎 GROWTH TECH", 25),
            ("day_losers", "📉 DIP / PUT SETUP", 25),
        ]

        def _fetch_screener(scr_id: str, tag: str, count: int):
            url = (
                "https://query1.finance.yahoo.com/v1/finance/screener/predefined/saved"
                f"?formatted=false&scrIds={scr_id}&count={count}"
            )
            resp = requests.get(url, headers=headers, timeout=4.0)
            if resp.status_code != 200:
                return scr_id, tag, []
            data = resp.json()
            quotes = data.get("finance", {}).get("result", [{}])[0].get("quotes", [])
            return scr_id, tag, quotes

        def _fetch_trending():
            url = "https://query1.finance.yahoo.com/v1/finance/trending/US?count=25"
            resp = requests.get(url, headers=headers, timeout=3.5)
            if resp.status_code != 200:
                return []
            res = resp.json().get("finance", {}).get("result", [{}])[0]
            return [str(q.get("symbol") or "").strip().upper() for q in (res.get("quotes") or []) if q.get("symbol")]

        trending_syms: List[str] = []
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = [pool.submit(_fetch_screener, sid, tag, cnt) for sid, tag, cnt in endpoints]
            trend_fut = pool.submit(_fetch_trending)
            for fut in as_completed(futs):
                try:
                    scr_id, tag, quotes = fut.result()
                    if quotes:
                        sources_hit += 1
                    for q in quotes:
                        raw_seen += 1
                        sym = str(q.get("symbol") or "").strip().upper()
                        if not cls._is_valid_us_ticker(sym):
                            continue
                        px = float(q.get("regularMarketPrice") or 0.0)
                        chg_pct = float(q.get("regularMarketChangePercent") or 0.0)
                        vol = int(q.get("regularMarketVolume") or 0)
                        if px < min_price or px > max_price or vol < min_volume:
                            continue
                        gscore = cls._compute_growth_velocity_score(px, chg_pct, vol, scr_id)
                        existing = discovered.get(sym)
                        if not existing or gscore > existing.get("screener_score", 0.0):
                            discovered[sym] = {
                                "symbol": sym,
                                "price": px,
                                "change_pct": round(chg_pct, 2),
                                "volume": vol,
                                "dollar_volume": round(px * vol, 0),
                                "tag": tag,
                                "screener_source": scr_id,
                                "screener_score": gscore,
                            }
                except Exception as e:
                    logger.debug(f"[DynamicMarketScreener] Screener fetch error: {e}")

            try:
                trending_syms = [s for s in trend_fut.result() if cls._is_valid_us_ticker(s)]
            except Exception:
                trending_syms = []

        # Backfill trending or broad liquid US leaders if screeners yielded fewer than target
        if len(discovered) < limit:
            backfill_pool = []
            seen_bf = set(discovered.keys())
            for s in trending_syms + BROAD_MARKET_UNIVERSE:
                if s not in seen_bf:
                    seen_bf.add(s)
                    backfill_pool.append(s)
            needed = min(len(backfill_pool), max(0, limit - len(discovered)))
            for s in backfill_pool[:needed]:
                discovered[s] = {
                    "symbol": s,
                    "price": 0.0,
                    "change_pct": 0.0,
                    "volume": 0,
                    "dollar_volume": 0.0,
                    "tag": "🌊 TRENDING MOVER" if s in trending_syms else "🏛️ LIQUID LEADER",
                    "screener_source": "trending_us" if s in trending_syms else "broad_universe",
                    "screener_score": 1.0 if s in trending_syms else 0.5,
                }

        candidates = list(discovered.values())
        candidates.sort(key=lambda x: x.get("screener_score", 0.0), reverse=True)
        top_candidates = candidates[:limit]

        cls._cache_ts = now
        cls._cached_symbols = [c["symbol"] for c in top_candidates]
        cls._cached_metadata = {c["symbol"]: c for c in top_candidates}
        cls._last_scan_stats = {
            "discovered_raw_count": max(raw_seen, len(discovered)),
            "qualified_count": len(discovered),
            "returned_count": len(top_candidates),
            "sources_hit": sources_hit,
            "updated_at": now,
        }

        return top_candidates

    @classmethod
    def resolve_tradeable_symbols(
        cls,
        user_config: Dict[str, Any],
        force_refresh: bool = False,
        force_full_market: bool = False,
    ) -> List[str]:
        """
        Resolves full-market scan symbols:
        - 'WATCHLIST_ONLY': strictly user watchlist (overridden when force_full_market=True)
        - 'DYNAMIC_SCREENER' / 'FULL_MARKET' / 'MARKET_WIDE': discovered whole-market movers + macro anchors
        - 'HYBRID' (default): Full-market movers ranked FIRST, followed by anchors & user watchlist up to 36 symbols.
        """
        screener_mode = str(user_config.get("investments_screener_mode") or "HYBRID").upper()
        raw_watchlist = str(user_config.get("investments_watchlist") or "SPY,QQQ,IWM,NVDA,TSLA,AMD")
        watchlist_symbols = [s.strip().upper() for s in raw_watchlist.split(",") if s.strip()]

        if screener_mode == "WATCHLIST_ONLY" and not force_full_market:
            return watchlist_symbols

        try:
            in_play = cls.discover_in_play_stocks(limit=30, force_refresh=force_refresh)
            in_play_symbols = [item["symbol"] for item in in_play]
        except Exception as e:
            logger.warning(f"[DynamicMarketScreener] Full-market discovery fallback to broad universe: {e}")
            combined_fb = []
            for s in watchlist_symbols + BROAD_MARKET_UNIVERSE:
                if s not in combined_fb and len(combined_fb) < 32:
                    combined_fb.append(s)
            return combined_fb

        if screener_mode in ("DYNAMIC_SCREENER", "FULL_MARKET", "MARKET_WIDE") and not force_full_market:
            combined = []
            seen = set()
            for s in in_play_symbols + DEFAULT_ANCHORS:
                if s not in seen and len(combined) < 36:
                    seen.add(s)
                    combined.append(s)
            return combined if combined else watchlist_symbols

        # HYBRID (Market-First): Dynamic full-market movers first, then macro anchors + watchlist
        combined = []
        seen = set()
        for s in in_play_symbols:
            if s not in seen and len(combined) < 30:
                seen.add(s)
                combined.append(s)

        for s in DEFAULT_ANCHORS + watchlist_symbols:
            if s not in seen and len(combined) < 36:
                seen.add(s)
                combined.append(s)

        return combined
