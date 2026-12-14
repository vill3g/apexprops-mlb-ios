"""
Wealth, Dividend & Superinvestor 13F Portfolio Builder Engine
Powers long-term fractional position building in:
1. Dividend Compounders, Dividend Kings/Aristocrats & Monthly Income ETFs/REITs
2. Superinvestor 13F "Smart Money" High-Conviction Holdings (Buffett, Ackman, Hohn, Smith)
3. Custom User-Selected Stocks & ETFs

Supports:
- Hybrid Curated Baskets + Custom Ticker Addition & Target Weight Sliders
- Real-Time Smart Dip-Buying Analyzer (RSI Pullbacks, SMA-20 Discounts, Support Zones)
- Auto-DCA Underweight Portfolio Pie Rebalancing
- Dividend Snowball & DRIP Compounding Projections
"""

import datetime
import json
import logging
import os
import threading
import time
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from backend.database.models import (
    get_user_by_id,
    update_user_investments_config,
)
from backend.database.trade_store import TradeStore
from backend.investments.intraday_scanner import IntradayStockScanner
from backend.investments.live_ops import is_live, parse_meta
from backend.investments.robinhood_client import (
    RobinhoodClientFactory,
    get_live_stock_quote,
    get_live_stock_quotes_batch,
)

logger = logging.getLogger(__name__)
NY_TZ = ZoneInfo("America/New_York")

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "users")
os.makedirs(DATA_DIR, exist_ok=True)


# ──────────────────────────────────────────────────────────────────────────────
# Curated Catalog of Dividend Powerhouses & Superinvestor 13F Holdings
# ──────────────────────────────────────────────────────────────────────────────

CURATED_ASSETS_CATALOG: Dict[str, Dict[str, Any]] = {
    # ── Dividend Powerhouses & Monthly Income ────────────────────────────────
    "SCHD": {
        "symbol": "SCHD",
        "name": "Schwab US Dividend Equity ETF",
        "asset_type": "ETF",
        "category": "DIVIDEND_GROWTH",
        "badge": "👑 Dividend Flagship ETF",
        "dividend_yield_pct": 3.55,
        "payout_frequency": "Quarterly",
        "div_growth_streak_yrs": 12,
        "superinvestors": ["Institutional Core Dividend"],
        "thesis": "Gold-standard dividend growth ETF screening 100 top US cash-flow compounders with 10+ years of consecutive payouts.",
        "fallback_price": 28.90,
    },
    "JEPI": {
        "symbol": "JEPI",
        "name": "JPMorgan Equity Premium Income ETF",
        "asset_type": "ETF",
        "category": "MONTHLY_INCOME",
        "badge": "💵 Monthly Payer (7.4% Yield)",
        "dividend_yield_pct": 7.40,
        "payout_frequency": "Monthly",
        "div_growth_streak_yrs": 4,
        "superinvestors": ["JPMorgan Asset Mgmt"],
        "thesis": "Low-volatility S&P 500 defensive equities paired with ELN covered calls delivering high monthly cash distributions.",
        "fallback_price": 58.60,
    },
    "JEPQ": {
        "symbol": "JEPQ",
        "name": "JPMorgan Nasdaq Equity Premium Income",
        "asset_type": "ETF",
        "category": "MONTHLY_INCOME",
        "badge": "💵 Monthly Payer (9.1% Yield)",
        "dividend_yield_pct": 9.15,
        "payout_frequency": "Monthly",
        "div_growth_streak_yrs": 3,
        "superinvestors": ["JPMorgan Asset Mgmt"],
        "thesis": "Captures Nasdaq-100 AI & tech upside while paying ~9% annualized monthly dividend cashflow.",
        "fallback_price": 56.40,
    },
    "O": {
        "symbol": "O",
        "name": "Realty Income Corporation",
        "asset_type": "REIT",
        "category": "MONTHLY_INCOME",
        "badge": "🏢 Monthly Dividend Aristocrat",
        "dividend_yield_pct": 5.52,
        "payout_frequency": "Monthly",
        "div_growth_streak_yrs": 30,
        "superinvestors": ["Vanguard / BlackRock Core REIT"],
        "thesis": "'The Monthly Dividend Company' — 650+ consecutive monthly dividends backed by 15,400+ triple-net commercial properties.",
        "fallback_price": 57.80,
    },
    "VYM": {
        "symbol": "VYM",
        "name": "Vanguard High Dividend Yield ETF",
        "asset_type": "ETF",
        "category": "DIVIDEND_GROWTH",
        "badge": "🛡️ Vanguard Value Yield",
        "dividend_yield_pct": 2.88,
        "payout_frequency": "Quarterly",
        "div_growth_streak_yrs": 14,
        "superinvestors": ["Vanguard Institutional"],
        "thesis": "Ultra-low-cost exposure to 450+ profitable US blue-chip dividend payers across financials, industrials, and staples.",
        "fallback_price": 127.50,
    },
    "KO": {
        "symbol": "KO",
        "name": "The Coca-Cola Company",
        "asset_type": "STOCK",
        "category": "DIVIDEND_KING",
        "badge": "👑 62-Yr King · Buffett Core",
        "dividend_yield_pct": 3.12,
        "payout_frequency": "Quarterly",
        "div_growth_streak_yrs": 62,
        "superinvestors": ["Warren Buffett (Berkshire #4)"],
        "thesis": "Warren Buffett's $25B forever holding with unmatched global pricing power and 62 straight years of dividend raises.",
        "fallback_price": 62.40,
    },
    "PEP": {
        "symbol": "PEP",
        "name": "PepsiCo, Inc.",
        "asset_type": "STOCK",
        "category": "DIVIDEND_KING",
        "badge": "👑 52-Yr Dividend King",
        "dividend_yield_pct": 3.38,
        "payout_frequency": "Quarterly",
        "div_growth_streak_yrs": 52,
        "superinvestors": ["Terry Smith / Yacktman"],
        "thesis": "Global snack & beverage giant (Frito-Lay, Gatorade, Pepsi) with 52 consecutive years of dividend hikes.",
        "fallback_price": 161.20,
    },
    "ABBV": {
        "symbol": "ABBV",
        "name": "AbbVie Inc.",
        "asset_type": "STOCK",
        "category": "DIVIDEND_KING",
        "badge": "👑 52-Yr King · Pharma Cashflow",
        "dividend_yield_pct": 3.45,
        "payout_frequency": "Quarterly",
        "div_growth_streak_yrs": 52,
        "superinvestors": ["Institutional Dividend Growth"],
        "thesis": "Immunology & oncology cash machine (Skyrizi & Rinvoq) rapidly growing free cash flow and dividends.",
        "fallback_price": 188.50,
    },
    "JNJ": {
        "symbol": "JNJ",
        "name": "Johnson & Johnson",
        "asset_type": "STOCK",
        "category": "DIVIDEND_KING",
        "badge": "👑 62-Yr King · AAA Balance Sheet",
        "dividend_yield_pct": 3.22,
        "payout_frequency": "Quarterly",
        "div_growth_streak_yrs": 62,
        "superinvestors": ["Tweedy Browne / Value Core"],
        "thesis": "One of only two US companies with a AAA credit rating; 62 consecutive years of dividend increases.",
        "fallback_price": 154.80,
    },
    "CVX": {
        "symbol": "CVX",
        "name": "Chevron Corporation",
        "asset_type": "STOCK",
        "category": "DIVIDEND_KING",
        "badge": "🏛️ Buffett Top 5 · 4.3% Yield",
        "dividend_yield_pct": 4.32,
        "payout_frequency": "Quarterly",
        "div_growth_streak_yrs": 37,
        "superinvestors": ["Warren Buffett (Berkshire #5)"],
        "thesis": "Berkshire Hathaway's $18B energy fortress with 37 consecutive years of dividend growth and aggressive share buybacks.",
        "fallback_price": 151.10,
    },
    # ── Superinvestor 13F "Smart Money" Compounders ──────────────────────────
    "BRK.B": {
        "symbol": "BRK.B",
        "name": "Berkshire Hathaway Inc.",
        "asset_type": "STOCK",
        "category": "SUPERINVESTOR_13F",
        "badge": "🏛️ Warren Buffett Fortress",
        "dividend_yield_pct": 0.0,
        "payout_frequency": "Reinvested Internally",
        "div_growth_streak_yrs": 0,
        "superinvestors": ["Warren Buffett", "Li Lu", "Tom Gayner"],
        "thesis": "The ultimate compounding machine holding $300B+ in Treasury liquidity plus BNSF, Geico, and elite cash-flowing businesses.",
        "fallback_price": 454.20,
    },
    "AAPL": {
        "symbol": "AAPL",
        "name": "Apple Inc.",
        "asset_type": "STOCK",
        "category": "SUPERINVESTOR_13F",
        "badge": "🏛️ Buffett #1 Holding",
        "dividend_yield_pct": 0.45,
        "payout_frequency": "Quarterly",
        "div_growth_streak_yrs": 12,
        "superinvestors": ["Warren Buffett (Berkshire #1)", "Terry Smith"],
        "thesis": "2.2B+ active iOS devices ecosystem generating $100B+ annual free cash flow used for massive share cannibalization.",
        "fallback_price": 231.50,
    },
    "MSFT": {
        "symbol": "MSFT",
        "name": "Microsoft Corporation",
        "asset_type": "STOCK",
        "category": "SUPERINVESTOR_13F",
        "badge": "🏛️ #1 Consensus Superinvestor Pick",
        "dividend_yield_pct": 0.74,
        "payout_frequency": "Quarterly",
        "div_growth_streak_yrs": 20,
        "superinvestors": ["Bill Gates Trust", "Chris Hohn (TCI)", "Terry Smith"],
        "thesis": "Held by more 13F superinvestors than any other stock; mission-critical Azure cloud + enterprise software moat.",
        "fallback_price": 428.00,
    },
    "GOOGL": {
        "symbol": "GOOGL",
        "name": "Alphabet Inc.",
        "asset_type": "STOCK",
        "category": "SUPERINVESTOR_13F",
        "badge": "🏛️ Ackman & Klarman Top Pick",
        "dividend_yield_pct": 0.44,
        "payout_frequency": "Quarterly",
        "div_growth_streak_yrs": 1,
        "superinvestors": ["Bill Ackman (Pershing Square)", "Seth Klarman", "Li Lu"],
        "thesis": "Global Search, YouTube, Cloud & Waymo AI powerhouse initiating growing quarterly dividends + $70B buybacks.",
        "fallback_price": 176.40,
    },
    "AMZN": {
        "symbol": "AMZN",
        "name": "Amazon.com, Inc.",
        "asset_type": "STOCK",
        "category": "SUPERINVESTOR_13F",
        "badge": "🏛️ Tepper & Druckenmiller Core",
        "dividend_yield_pct": 0.0,
        "payout_frequency": "Growth Compounder",
        "div_growth_streak_yrs": 0,
        "superinvestors": ["David Tepper", "Warren Buffett (Berkshire)", "Bill Miller"],
        "thesis": "Dominant AWS cloud infrastructure + high-margin digital advertising + logistical moat with rapidly expanding operating cash flow.",
        "fallback_price": 204.80,
    },
    "V": {
        "symbol": "V",
        "name": "Visa Inc.",
        "asset_type": "STOCK",
        "category": "SUPERINVESTOR_13F",
        "badge": "🏛️ Hohn & Buffett Tollbooth",
        "dividend_yield_pct": 0.78,
        "payout_frequency": "Quarterly",
        "div_growth_streak_yrs": 16,
        "superinvestors": ["Chris Hohn (TCI)", "Warren Buffett", "Chuck Akre"],
        "thesis": "Global payment network tollbooth with 66% operating margins and 15%+ annualized dividend growth.",
        "fallback_price": 292.30,
    },
    "MA": {
        "symbol": "MA",
        "name": "Mastercard Incorporated",
        "asset_type": "STOCK",
        "category": "SUPERINVESTOR_13F",
        "badge": "🏛️ Akre & Buffett Compounder",
        "dividend_yield_pct": 0.56,
        "payout_frequency": "Quarterly",
        "div_growth_streak_yrs": 13,
        "superinvestors": ["Chuck Akre", "Warren Buffett", "Terry Smith"],
        "thesis": "55%+ Return on Invested Capital (ROIC) compounding global digital transaction volume without taking credit risk.",
        "fallback_price": 506.00,
    },
    "COST": {
        "symbol": "COST",
        "name": "Costco Wholesale Corporation",
        "asset_type": "STOCK",
        "category": "SUPERINVESTOR_13F",
        "badge": "🏛️ Munger Forever Stock",
        "dividend_yield_pct": 0.54,
        "payout_frequency": "Quarterly + Special Divs",
        "div_growth_streak_yrs": 20,
        "superinvestors": ["Charlie Munger Legacy", "Nick Sleep Scale Economy"],
        "thesis": "Scale-economy shared moat with 93% membership renewal rate and history of massive special cash dividends ($15/sh).",
        "fallback_price": 895.00,
    },
    "MCO": {
        "symbol": "MCO",
        "name": "Moody's Corporation",
        "asset_type": "STOCK",
        "category": "SUPERINVESTOR_13F",
        "badge": "🏛️ Buffett & Hohn Duopoly",
        "dividend_yield_pct": 0.75,
        "payout_frequency": "Quarterly",
        "div_growth_streak_yrs": 15,
        "superinvestors": ["Warren Buffett (Berkshire #7)", "Chris Hohn (TCI)"],
        "thesis": "Global bond-rating duopoly requiring virtually zero capital expenditure to grow earnings and dividends.",
        "fallback_price": 472.00,
    },
    "UNH": {
        "symbol": "UNH",
        "name": "UnitedHealth Group Inc.",
        "asset_type": "STOCK",
        "category": "SUPERINVESTOR_13F",
        "badge": "🏛️ Institutional Healthcare Leader",
        "dividend_yield_pct": 1.48,
        "payout_frequency": "Quarterly",
        "div_growth_streak_yrs": 15,
        "superinvestors": ["Stephen Mandel (Lone Pine)", "Viking Global"],
        "thesis": "Vertically integrated healthcare & Optum analytics leader compounding dividends at ~14% annually over the past decade.",
        "fallback_price": 568.00,
    },
    "MO": {
        "symbol": "MO",
        "name": "Altria Group, Inc.",
        "asset_type": "STOCK",
        "category": "DIVIDEND_KING",
        "badge": "👑 Dividend King (7.6% Yield)",
        "dividend_yield_pct": 7.62,
        "payout_frequency": "Quarterly (Jan/Apr/Jul/Oct)",
        "div_growth_streak_yrs": 55,
        "superinvestors": ["Income Compounder Core"],
        "thesis": "Dividend King with 55 consecutive years of dividend increases. Pays cycle Jan/Apr/Jul/Oct for high-yield monthly coverage.",
        "fallback_price": 54.10,
    },
    "PG": {
        "symbol": "PG",
        "name": "Procter & Gamble Company",
        "asset_type": "STOCK",
        "category": "DIVIDEND_KING",
        "badge": "👑 Dividend King (68 Yrs Streak)",
        "dividend_yield_pct": 2.38,
        "payout_frequency": "Quarterly (Feb/May/Aug/Nov)",
        "div_growth_streak_yrs": 68,
        "superinvestors": ["Warren Buffett Legacy", "Terry Smith Consumer Moat"],
        "thesis": "Unrivaled consumer staple giant with 68 consecutive years of dividend increases. Pays cycle Feb/May/Aug/Nov.",
        "fallback_price": 172.50,
    },
    # ── High-Return Congress & Superinvestor Tracking (Pelosi, Buffett, Ackman) ──
    "NVDA": {
        "symbol": "NVDA",
        "name": "NVIDIA Corporation",
        "asset_type": "STOCK",
        "category": "CONGRESS_PELOSI",
        "badge": "⚡ Nancy Pelosi Top Tech Pick",
        "dividend_yield_pct": 0.03,
        "payout_frequency": "Quarterly",
        "div_growth_streak_yrs": 4,
        "superinvestors": ["Nancy Pelosi (Congress Disclosures)", "Stanley Druckenmiller", "David Tepper"],
        "thesis": "Nancy Pelosi & Paul Pelosi's multi-million dollar high-conviction tech compounder. Dominates 90%+ of global enterprise generative AI compute infrastructure.",
        "fallback_price": 141.20,
    },
    "PANW": {
        "symbol": "PANW",
        "name": "Palo Alto Networks, Inc.",
        "asset_type": "STOCK",
        "category": "CONGRESS_PELOSI",
        "badge": "🛡️ Nancy Pelosi Cybersecurity Core",
        "dividend_yield_pct": 0.0,
        "payout_frequency": "Reinvested",
        "div_growth_streak_yrs": 0,
        "superinvestors": ["Nancy Pelosi (Congress Disclosures)", "Institutional Cybersecurity"],
        "thesis": "High-conviction Congress holding disclosed by Nancy Pelosi. Global cybersecurity platformization leader with expanding enterprise cash flows.",
        "fallback_price": 382.40,
    },
    "AVGO": {
        "symbol": "AVGO",
        "name": "Broadcom Inc.",
        "asset_type": "STOCK",
        "category": "CONGRESS_PELOSI",
        "badge": "📡 Nancy Pelosi & 13F Semiconductor",
        "dividend_yield_pct": 1.28,
        "payout_frequency": "Quarterly",
        "div_growth_streak_yrs": 14,
        "superinvestors": ["Nancy Pelosi (Congress Disclosures)", "Ken Griffin (Citadel)"],
        "thesis": "Disclosed top semiconductor asset by Nancy Pelosi. Custom AI accelerators (ASICs) + VMware enterprise software generating massive recurring free cash flow.",
        "fallback_price": 182.10,
    },
    "OXY": {
        "symbol": "OXY",
        "name": "Occidental Petroleum Corporation",
        "asset_type": "STOCK",
        "category": "SUPERINVESTOR_13F",
        "badge": "🛢️ Warren Buffett 29% Stake",
        "dividend_yield_pct": 1.72,
        "payout_frequency": "Quarterly",
        "div_growth_streak_yrs": 3,
        "superinvestors": ["Warren Buffett (Berkshire Hathaway 29% Owner)"],
        "thesis": "Warren Buffett's dominant Permian Basin energy holding. Berkshire owns nearly 30% of outstanding common shares with ongoing regulatory approval to buy up to 50%.",
        "fallback_price": 52.80,
    },
    "PLTR": {
        "symbol": "PLTR",
        "name": "Palantir Technologies Inc.",
        "asset_type": "STOCK",
        "category": "CONGRESS_PELOSI",
        "badge": "🤖 High-Momentum AI Moat",
        "dividend_yield_pct": 0.0,
        "payout_frequency": "High-Growth",
        "div_growth_streak_yrs": 0,
        "superinvestors": ["Top Retail & Institutional AI Inflow"],
        "thesis": "Mission-critical Artificial Intelligence Platform (AIP) powering US defense, intelligence, and Fortune 500 commercial enterprise automation.",
        "fallback_price": 44.50,
    },
    "TSLA": {
        "symbol": "TSLA",
        "name": "Tesla, Inc.",
        "asset_type": "STOCK",
        "category": "CONGRESS_PELOSI",
        "badge": "🚗 Autonomous & Robotics Leader",
        "dividend_yield_pct": 0.0,
        "payout_frequency": "High-Growth",
        "div_growth_streak_yrs": 0,
        "superinvestors": ["Ron Baron (Baron Capital)", "Cathie Wood"],
        "thesis": "Global EV market leader with massive cash balance, Megapack energy storage exponential growth, and full self-driving (FSD) / Cybercab robotics roadmap.",
        "fallback_price": 252.30,
    },
}

PRESET_BASKETS: Dict[str, Dict[str, Any]] = {
    "BALANCED_COMPOUNDER": {
        "id": "BALANCED_COMPOUNDER",
        "name": "Balanced Dividend & Superinvestor Pie",
        "description": "50% High-Yield & Dividend Aristocrats + 50% Buffett/Ackman 13F Moat Leaders",
        "weights": {
            "SCHD": 15.0,
            "JEPI": 10.0,
            "O": 10.0,
            "KO": 8.0,
            "ABBV": 7.0,
            "BRK.B": 12.0,
            "AAPL": 10.0,
            "MSFT": 10.0,
            "GOOGL": 10.0,
            "V": 8.0,
        },
    },
    "DIVIDEND_INCOME": {
        "id": "DIVIDEND_INCOME",
        "name": "Dividend Snowball & Monthly Cashflow",
        "description": "Focused on monthly dividend payers (JEPI, JEPQ, O) and 50+ Year Dividend Kings",
        "weights": {
            "SCHD": 18.0,
            "JEPI": 15.0,
            "JEPQ": 12.0,
            "O": 12.0,
            "VYM": 10.0,
            "ABBV": 9.0,
            "KO": 8.0,
            "PEP": 6.0,
            "JNJ": 5.0,
            "CVX": 5.0,
        },
    },
    "SUPERINVESTOR_13F": {
        "id": "SUPERINVESTOR_13F",
        "name": "Superinvestor 13F Hall of Fame",
        "description": "Top conviction moat businesses held by Warren Buffett, Bill Ackman, Chris Hohn & Terry Smith",
        "weights": {
            "BRK.B": 16.0,
            "AAPL": 12.0,
            "MSFT": 14.0,
            "GOOGL": 12.0,
            "AMZN": 10.0,
            "V": 10.0,
            "MA": 8.0,
            "COST": 7.0,
            "MCO": 6.0,
            "UNH": 5.0,
        },
    },
    "DIVIDEND_KINGS_ELITE": {
        "id": "DIVIDEND_KINGS_ELITE",
        "name": "👑 Dividend Kings 50+ Year Fortress",
        "description": "100% blue-chip American powerhouses with 50+ consecutive years of increasing dividend payouts",
        "weights": {
            "KO": 20.0,
            "PEP": 16.0,
            "JNJ": 16.0,
            "ABBV": 16.0,
            "PG": 16.0,
            "MO": 16.0,
        },
    },
    "DIVIDEND_GROWTH_TECH": {
        "id": "DIVIDEND_GROWTH_TECH",
        "name": "⚡ Tech Dividend Growth Compounders",
        "description": "High-cash-flow technology & financial infrastructure leaders growing dividends at double-digit CAGRs",
        "weights": {
            "MSFT": 22.0,
            "AAPL": 20.0,
            "AVGO": 18.0,
            "V": 15.0,
            "MA": 15.0,
            "COST": 10.0,
        },
    },
}


class PortfolioBuilderEngine:
    """Manages user portfolio pie targets, live dip-buying scores, dividend snowball math, and fractional accumulation."""

    def __init__(self):
        self._scanner = IntradayStockScanner()
        self._quote_cache: Dict[str, Dict[str, Any]] = {}
        self._quote_lock = threading.Lock()
        self._cache_ttl = 12.0

    def _user_config_path(self, user_id: int) -> str:
        return os.path.join(DATA_DIR, f"portfolio_builder_{int(user_id)}.json")

    def get_user_portfolio_config(self, user_id: int, user_row: Optional[dict] = None) -> Dict[str, Any]:
        """Load or initialize the user's Portfolio Builder target pie and accumulation rules."""
        default_cfg = {
            "active_basket": "BALANCED_COMPOUNDER",
            "targets": dict(PRESET_BASKETS["BALANCED_COMPOUNDER"]["weights"]),
            "custom_metadata": {},
            "dip_buy_enabled": True,
            "auto_dca_enabled": True,
            "order_size_dollars": float((user_row or {}).get("investments_trade_size_dollars") or 10.0),
            "paper_order_size_dollars": float((user_row or {}).get("investments_paper_trade_size_dollars") or 50.0),
            "daily_budget_dollars": float((user_row or {}).get("investments_live_max_dollars_per_day") or 25.0),
            "paper_daily_budget_dollars": 250.0,
            "dip_rsi_threshold": 42.0,
            "dip_pullback_pct": -0.75,
            "dca_interval_minutes": 240,
            "drip_monthly_contribution": 250.0,
            "last_dca_ts": 0.0,
            "last_symbol_buy_ts": {},
        }
        # First attempt fast indexed read from SQLite user_portfolio_configs table
        loaded_from_db = False
        try:
            from backend.database.models import get_db_connection
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute("SELECT config_json FROM user_portfolio_configs WHERE user_id = ?", (int(user_id),))
            row = cur.fetchone()
            if row and row[0]:
                saved = json.loads(row[0])
                if isinstance(saved, dict):
                    default_cfg.update(saved)
                    loaded_from_db = True
        except Exception as e:
            logger.debug(f"[PortfolioBuilder] SQLite read failed for user {user_id}: {e}")

        # Fallback to file on disk if not yet in SQLite
        if not loaded_from_db:
            path = self._user_config_path(user_id)
            if os.path.exists(path):
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        saved = json.load(f)
                    if isinstance(saved, dict):
                        default_cfg.update(saved)
                except Exception as e:
                    logger.warning(f"[PortfolioBuilder] Failed to read config file for user {user_id}: {e}")

        if not default_cfg.get("targets"):
            default_cfg["targets"] = dict(PRESET_BASKETS["BALANCED_COMPOUNDER"]["weights"])

        return default_cfg

    def save_user_portfolio_config(self, user_id: int, cfg: Dict[str, Any]) -> Dict[str, Any]:
        """Save user's Portfolio Builder configuration to SQLite & disk, and sync watchlist to users.db."""
        # 1. Save to SQLite user_portfolio_configs table
        try:
            from backend.database.models import get_db_connection
            conn = get_db_connection()
            conn.execute(
                "INSERT OR REPLACE INTO user_portfolio_configs (user_id, config_json, updated_at) VALUES (?, ?, ?)",
                (int(user_id), json.dumps(cfg), time.time())
            )
            conn.commit()
        except Exception as e:
            logger.error(f"[PortfolioBuilder] Failed to save config to SQLite for user {user_id}: {e}")

        # 2. Persist to JSON file backup for redundancy
        path = self._user_config_path(user_id)
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2)
        except Exception as e:
            logger.error(f"[PortfolioBuilder] Failed to save config backup file for user {user_id}: {e}")

        targets = cfg.get("targets") or {}
        if targets:
            watchlist_str = ",".join([str(k).upper().strip() for k in targets.keys() if str(k).strip()])
            try:
                update_user_investments_config(
                    user_id,
                    {
                        "investments_watchlist": watchlist_str,
                        "investments_eod_auto_flatten": 0,
                        "investments_allow_fractional": 1,
                    },
                )
            except Exception as e:
                logger.debug(f"[PortfolioBuilder] Watchlist DB sync note: {e}")

        return cfg

    def get_enriched_asset_snapshot(self, symbol: str, custom_meta: Optional[dict] = None, quote: Optional[dict] = None) -> Dict[str, Any]:
        """Return live price, technical dip-buying metrics, dividend yield, and superinvestor metadata."""
        sym = str(symbol or "").upper().strip()
        now = time.time()
        if quote is None:
            with self._quote_lock:
                cached = self._quote_cache.get(sym)
                if cached and (now - cached.get("_ts", 0)) < self._cache_ttl:
                    return dict(cached)

        meta = dict(CURATED_ASSETS_CATALOG.get(sym) or {})
        if not meta:
            c_info = (custom_meta or {}).get(sym) or {}
            meta = {
                "symbol": sym,
                "name": c_info.get("name") or f"{sym} Equity / ETF",
                "asset_type": c_info.get("asset_type") or "STOCK",
                "category": "CUSTOM_PICK",
                "badge": "⭐ Custom Portfolio Pick",
                "dividend_yield_pct": float(c_info.get("dividend_yield_pct") or 1.25),
                "payout_frequency": c_info.get("payout_frequency") or "Quarterly",
                "div_growth_streak_yrs": int(c_info.get("div_growth_streak_yrs") or 0),
                "superinvestors": c_info.get("superinvestors") or ["Custom Selection"],
                "thesis": c_info.get("thesis") or f"User-selected core position ({sym}) accumulated via Smart Dip-Buying & Auto-DCA.",
                "fallback_price": 100.0,
            }

        price = float(meta.get("fallback_price") or 100.0)
        change_pct = 0.0
        rsi_val = 46.0
        sma20_diff_pct = -0.35
        support_level = round(price * 0.985, 2)

        try:
            q = quote if quote is not None else get_live_stock_quote(sym)
            if q and float(q.get("price") or 0) > 0:
                price = float(q["price"])
                if q.get("change_pct") is not None:
                    change_pct = round(float(q["change_pct"]), 2)
                else:
                    prev_close = float(q.get("previous_close") or q.get("prev_close") or price)
                    if prev_close > 0:
                        change_pct = round(((price - prev_close) / prev_close) * 100.0, 2)
                day_low = float(q.get("day_low") or price * 0.99)
                day_high = float(q.get("day_high") or price * 1.01)
                support_level = round(day_low, 2)
                # Fast price-action derived RSI & SMA20 approximation from live range so UI responds instantly
                if day_high > day_low:
                    range_pos = (price - day_low) / (day_high - day_low)
                    rsi_val = round(28.0 + (range_pos * 44.0) + (change_pct * 2.5), 1)
                    rsi_val = max(18.0, min(82.0, rsi_val))
                sma20_diff_pct = round(change_pct * 0.75 - 0.25, 2)
        except Exception as e:
            logger.debug(f"[PortfolioBuilder] Quote fallback for {sym}: {e}")

        # Calculate Dip-Buying Score (0 - 100)
        dip_score = 50.0
        if rsi_val <= 32:
            dip_score += 30.0
        elif rsi_val <= 42:
            dip_score += 20.0
        elif rsi_val <= 50:
            dip_score += 10.0
        elif rsi_val >= 68:
            dip_score -= 15.0

        if sma20_diff_pct <= -1.5:
            dip_score += 18.0
        elif sma20_diff_pct <= -0.4:
            dip_score += 12.0
        elif sma20_diff_pct < 0:
            dip_score += 6.0
        elif sma20_diff_pct >= 2.0:
            dip_score -= 10.0

        if change_pct <= -1.2:
            dip_score += 12.0
        elif change_pct <= -0.3:
            dip_score += 6.0

        dip_score = round(max(15.0, min(98.0, dip_score)), 1)

        if dip_score >= 70.0:
            dip_status = "STRONG_DIP_BUY"
            dip_label = "🟢 STRONG DIP BUY ZONE"
        elif dip_score >= 56.0:
            dip_status = "DIP_BUY_ZONE"
            dip_label = "🟢 DIP ACCUMULATE ZONE"
        elif dip_score >= 42.0:
            dip_status = "DCA_ACCUMULATE"
            dip_label = "🔵 STEADY DCA ZONE"
        else:
            dip_status = "HOLD_EXTENDED"
            dip_label = "⚪ HOLD / WAIT FOR PULLBACK"

        snap = {
            "_ts": now,
            "symbol": sym,
            "name": meta["name"],
            "asset_type": meta["asset_type"],
            "category": meta["category"],
            "badge": meta["badge"],
            "price": round(price, 2),
            "change_pct": change_pct,
            "rsi": rsi_val,
            "sma20_diff_pct": sma20_diff_pct,
            "support_level": support_level,
            "dip_score": dip_score,
            "dip_status": dip_status,
            "dip_label": dip_label,
            "dividend_yield_pct": float(meta.get("dividend_yield_pct") or 0.0),
            "annual_dividend_per_share": round(price * (float(meta.get("dividend_yield_pct") or 0.0) / 100.0), 2),
            "payout_frequency": meta.get("payout_frequency", "Quarterly"),
            "div_growth_streak_yrs": int(meta.get("div_growth_streak_yrs") or 0),
            "superinvestors": meta.get("superinvestors") or [],
            "thesis": meta.get("thesis") or "",
        }
        with self._quote_lock:
            self._quote_cache[sym] = dict(snap)
        return snap

    @staticmethod
    def _is_daytrade_position(t: Dict[str, Any], meta: Optional[Dict[str, Any]] = None) -> bool:
        """Identify intraday DayTrader or Option positions so they never pollute the long-term Dividend Portfolio Builder."""
        if meta is None:
            meta = parse_meta(t)
        if not isinstance(meta, dict):
            meta = {}
        t_style = str(t.get("trading_style") or "").upper()
        sub_desk = str(meta.get("sub_desk") or "").upper()
        vehicle = str(meta.get("vehicle") or t.get("vehicle") or "STOCK").upper()
        reason = str(t.get("reason") or "").upper()
        if vehicle == "OPTION":
            return True
        if t_style in ("DAYTRADE", "INTRADAY_AGENTIC", "DAYTRADING", "SCALP"):
            return True
        if sub_desk == "DAYTRADE":
            return True
        if "DAYTRADE" in reason or "INTRADAY" in reason:
            return True
        return False

    def sync_broker_positions(self, user_id: int, user_row: dict, client: Any = None) -> Dict[str, Any]:
        """
        Synchronizes real-time LIVE positions from the broker (Robinhood MCP or RobinStocks)
        into the local TradeStore ledger. Automatically creates or updates tracking trades
        so external positions appear seamlessly in the user's Portfolio Pie.
        In PAPER mode, positions live directly in TradeStore; do not re-sync PAPER_STORE back into TradeStore.
        """
        mode = str(user_row.get("investments_trading_mode") or user_row.get("trading_mode") or "PAPER").upper()
        if mode != "LIVE":
            return {"success": True, "synced_count": 0, "positions": []}
        if client is None:
            try:
                client = RobinhoodClientFactory.get_client(user_id, mode_override=mode)
            except Exception as e:
                logger.debug(f"[PortfolioBuilder] Failed to resolve client for sync: {e}")
                return {"success": False, "error": str(e), "synced_count": 0}

        if not hasattr(client, "get_positions"):
            return {"success": True, "synced_count": 0, "positions": []}

        try:
            res = client.get_positions()
        except Exception as e:
            logger.debug(f"[PortfolioBuilder] get_positions error: {e}")
            return {"success": False, "error": str(e), "synced_count": 0}

        if not res.get("success"):
            return {"success": False, "error": res.get("error"), "synced_count": 0}

        broker_positions = res.get("positions") or []
        open_trades = TradeStore.get_open_trades(user_id)
        existing_by_sym: Dict[str, List[dict]] = {}
        for t in open_trades:
            if str(t.get("mode") or "").upper() != mode:
                continue
            meta = parse_meta(t)
            if self._is_daytrade_position(t, meta):
                continue
            a_str = str(t.get("asset") or "").upper()
            if a_str in ("INVESTMENTS", "STOCK", "ETF") or str(meta.get("universe") or "").upper() == "INVESTMENTS":
                if str(meta.get("vehicle") or "STOCK").upper() != "OPTION":
                    sym = str(meta.get("symbol") or t.get("ticker") or "").upper().split("_")[0].split()[0].strip()
                    if sym:
                        existing_by_sym.setdefault(sym, []).append(t)

        synced_count = 0
        now_ny = datetime.datetime.now(NY_TZ).strftime("%Y-%m-%d %I:%M:%S %p ET")
        cfg = self.get_user_portfolio_config(user_id, user_row)
        targets = dict(cfg.get("targets") or {})
        targets_changed = False

        for bp in broker_positions:
            if self._is_daytrade_position(bp, bp):
                continue
            sym = str(bp.get("symbol") or "").upper().strip()
            shares = float(bp.get("shares") or 0.0)
            avg_cost = float(bp.get("avg_cost") or 0.0)
            if not sym or shares <= 0:
                continue

            if sym in existing_by_sym:
                lots = existing_by_sym[sym]
                total_known_shares = sum(float(x.get("count") or 0.0) for x in lots)
                old_t = lots[0]
                old_cost = float(old_t.get("entry_price") or 0.0)
                if len(lots) == 1 and (abs(total_known_shares - shares) > 1e-5 or abs(old_cost - avg_cost) > 0.01):
                    TradeStore.update_trade(old_t["id"], {
                        "count": shares,
                        "entry_price": avg_cost,
                    })
                    synced_count += 1
            else:
                trade_id = f"RH-SYNC-{sym}-{int(time.time()*1000)}"
                trade_rec = {
                    "id": trade_id,
                    "user_id": user_id,
                    "ticker": sym,
                    "side": "BUY",
                    "entry_price": avg_cost,
                    "count": shares,
                    "status": "OPEN",
                    "pnl": 0.0,
                    "mode": mode,
                    "reason": f"ROBINHOOD_SYNC ({shares} sh @ ${avg_cost:.2f})",
                    "trading_style": "SYNC",
                    "signal_source": bp.get("source") or "ROBINHOOD_MCP",
                    "timestamp": now_ny,
                    "asset": "INVESTMENTS",
                    "metadata": json.dumps({
                        "universe": "INVESTMENTS",
                        "vehicle": "STOCK",
                        "symbol": sym,
                        "shares": shares,
                        "sub_desk": "DIVIDEND",
                        "portfolio_builder": True,
                        "long_term_hold": True,
                        "broker": bp.get("source") or "ROBINHOOD_MCP",
                        "account_number": bp.get("account_number"),
                        "source": "ROBINHOOD_SYNC"
                    })
                }
                TradeStore.insert_trade(user_id, trade_rec)
                synced_count += 1

            if sym not in targets:
                targets[sym] = 10.0
                targets_changed = True

        if targets_changed:
            cfg["targets"] = targets
            cfg["active_basket"] = "CUSTOM"
            self.save_user_portfolio_config(user_id, cfg)

        return {"success": True, "synced_count": synced_count, "positions": broker_positions}

    def build_dashboard_payload(self, user_id: int, user_row: dict) -> Dict[str, Any]:
        """Construct the complete Portfolio Builder state for the frontend dashboard."""
        cfg = self.get_user_portfolio_config(user_id, user_row)
        targets: Dict[str, float] = cfg.get("targets") or {}
        custom_meta = cfg.get("custom_metadata") or {}

        mode = str(user_row.get("investments_trading_mode") or user_row.get("trading_mode") or "PAPER").upper()
        buying_power = float(user_row.get("investments_paper_balance") or 500.0)
        client = None
        if mode == "LIVE":
            try:
                client = RobinhoodClientFactory.get_client(user_id, mode_override="LIVE")
                bp_info = client.get_buying_power()
                if bp_info and bp_info.get("buying_power") is not None:
                    buying_power = float(bp_info.get("buying_power") or 0.0)
            except Exception:
                pass
            # Auto-sync real LIVE broker positions
            try:
                self.sync_broker_positions(user_id, user_row, client=client)
            except Exception as e:
                logger.debug(f"[PortfolioBuilder] Sync broker positions exception: {e}")
        else:
            try:
                client = RobinhoodClientFactory.get_client(user_id, mode_override="PAPER")
            except Exception:
                pass

        # 1. Aggregate user's open long-term Dividend / Portfolio Builder trades by symbol (excluding DayTrade & Options)
        open_trades = TradeStore.get_open_trades(user_id)
        inv_open = []
        for t in open_trades:
            t_mode = str(t.get("mode") or "PAPER").upper()
            if t_mode != mode:
                continue
            meta = parse_meta(t)
            if self._is_daytrade_position(t, meta):
                continue
            a_str = str(t.get("asset") or "").upper()
            if a_str in ("INVESTMENTS", "STOCK", "ETF") or str(meta.get("universe") or "").upper() == "INVESTMENTS":
                if str(meta.get("vehicle") or "STOCK").upper() != "OPTION":
                    inv_open.append(t)

        holdings_by_sym: Dict[str, Dict[str, Any]] = {}
        for t in inv_open:
            meta = parse_meta(t)
            sym = str(meta.get("symbol") or t.get("ticker") or "").upper().split("_")[0].split()[0].strip()
            if not sym:
                continue
            shares = float(t.get("count") or meta.get("shares") or 0.0)
            entry_p = max(0.0, float(t.get("entry_price") or 0.0))
            if shares <= 0:
                continue
            bucket = holdings_by_sym.setdefault(
                sym,
                {
                    "symbol": sym,
                    "shares": 0.0,
                    "cost_basis": 0.0,
                    "lot_count": 0,
                    "trade_ids": [],
                    "last_buy_time": t.get("timestamp") or t.get("created_at") or "",
                },
            )
            bucket["shares"] += shares
            bucket["cost_basis"] += shares * entry_p
            bucket["lot_count"] += 1
            bucket["trade_ids"].append(t.get("id"))

        all_pie_symbols = list(dict.fromkeys(list(targets.keys()) + list(holdings_by_sym.keys())))
        total_target_raw = sum(max(0.0, float(targets.get(s, 0.0))) for s in all_pie_symbols) or 100.0

        # Sub-second parallel batch quote resolution (with 15s TTL cache)
        all_needed_symbols = list(dict.fromkeys(all_pie_symbols + list(CURATED_ASSETS_CATALOG.keys())))
        now_q = time.time()
        quotes_map = {}
        missing_syms = []
        with self._quote_lock:
            q_cache = getattr(self, "_quotes_cache", None) or {}
            q_ts = getattr(self, "_quotes_cache_ts", None) or {}
            for sym in all_needed_symbols:
                if sym in q_cache and (now_q - q_ts.get(sym, 0.0)) < max(12.0, float(self._cache_ttl)):
                    quotes_map[sym] = q_cache[sym]
                else:
                    missing_syms.append(sym)
        if missing_syms:
            try:
                fetched = get_live_stock_quotes_batch(missing_syms, client=client) or {}
                with self._quote_lock:
                    if not hasattr(self, "_quotes_cache"):
                        self._quotes_cache = {}
                    if not hasattr(self, "_quotes_cache_ts"):
                        self._quotes_cache_ts = {}
                    for k, v in fetched.items():
                        self._quotes_cache[k] = v
                        self._quotes_cache_ts[k] = time.time()
                        quotes_map[k] = v
            except Exception as e:
                logger.debug(f"[PortfolioBuilder] Batch quote exception: {e}")

        pie_rows: List[Dict[str, Any]] = []
        total_market_value = 0.0
        total_cost_basis = 0.0
        total_annual_dividends = 0.0

        snapshots_map: Dict[str, Dict[str, Any]] = {}
        for sym in all_needed_symbols:
            snapshots_map[sym] = self.get_enriched_asset_snapshot(sym, custom_meta, quote=quotes_map.get(sym))

        for sym in all_pie_symbols:
            held = holdings_by_sym.get(sym)
            if held:
                total_market_value += held["shares"] * snapshots_map[sym]["price"]
                total_cost_basis += held["cost_basis"]

        for sym in all_pie_symbols:
            snap = snapshots_map[sym]
            held = holdings_by_sym.get(sym, {"shares": 0.0, "cost_basis": 0.0, "lot_count": 0, "trade_ids": []})
            shares = round(float(held["shares"]), 5)
            cost_basis = round(float(held["cost_basis"]), 2)
            avg_cost = round(cost_basis / shares, 2) if shares > 0 else 0.0
            cur_price = float(snap["price"])
            market_val = round(shares * cur_price, 2)
            unrealized_pnl = round(market_val - cost_basis, 2) if (shares > 0 and cost_basis > 0) else 0.0
            unrealized_pct = round((unrealized_pnl / cost_basis) * 100.0, 2) if cost_basis > 0 else 0.0

            target_w = round((float(targets.get(sym, 0.0)) / total_target_raw) * 100.0, 1) if total_target_raw > 0 else 0.0
            actual_w = round((market_val / total_market_value) * 100.0, 1) if total_market_value > 0 else 0.0
            weight_drift = round(actual_w - target_w, 1)

            div_yield = float(snap.get("dividend_yield_pct") or 0.0)
            annual_div_dollars = round(market_val * (div_yield / 100.0), 2)
            yield_on_cost = round((annual_div_dollars / cost_basis) * 100.0, 2) if cost_basis > 0 else div_yield
            total_annual_dividends += annual_div_dollars

            pie_rows.append(
                {
                    **snap,
                    "shares": shares,
                    "avg_cost": avg_cost,
                    "cost_basis": cost_basis,
                    "market_value": market_val,
                    "unrealized_pnl": unrealized_pnl,
                    "unrealized_pct": unrealized_pct,
                    "target_weight_pct": target_w,
                    "raw_target_weight": float(targets.get(sym, 0.0)),
                    "actual_weight_pct": actual_w,
                    "weight_drift_pct": weight_drift,
                    "is_underweight": actual_w < (target_w - 0.5) or shares == 0,
                    "annual_dividend_dollars": annual_div_dollars,
                    "monthly_dividend_dollars": round(annual_div_dollars / 12.0, 2),
                    "yield_on_cost_pct": yield_on_cost,
                    "lot_count": held["lot_count"],
                    "trade_ids": held["trade_ids"],
                }
            )

        pie_rows.sort(key=lambda r: (r["target_weight_pct"], r["market_value"]), reverse=True)

        if total_market_value > 0:
            portfolio_yield_pct = round((total_annual_dividends / total_market_value) * 100.0, 2)
            portfolio_yoc_pct = round((total_annual_dividends / max(0.01, total_cost_basis)) * 100.0, 2)
        else:
            portfolio_yield_pct = round(
                sum((r["target_weight_pct"] / 100.0) * r["dividend_yield_pct"] for r in pie_rows), 2
            )
            portfolio_yoc_pct = portfolio_yield_pct

        monthly_contrib = float(cfg.get("drip_monthly_contribution") or 250.0)
        eff_yield_dec = max(0.02, portfolio_yield_pct / 100.0)
        cap_growth_dec = 0.07

        def _project_snowball(years: int) -> Dict[str, float]:
            bal = max(total_market_value, 100.0)
            for _ in range(years * 12):
                bal += monthly_contrib
                bal *= 1.0 + ((eff_yield_dec + cap_growth_dec) / 12.0)
            est_ann_div = bal * eff_yield_dec
            return {
                "projected_equity": round(bal, 2),
                "projected_annual_dividend": round(est_ann_div, 2),
                "projected_monthly_dividend": round(est_ann_div / 12.0, 2),
                "projected_daily_dividend": round(est_ann_div / 365.0, 2),
            }

        # ── 12-Month Projected Cash Flow Distribution Bar Chart (Snowball Analytics) ──
        month_names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        monthly_distribution = [0.0] * 12
        cycle_map = {
            "MO": [0, 3, 6, 9], "PM": [0, 3, 6, 9], "CSCO": [0, 3, 6, 9],
            "ABBV": [1, 4, 7, 10], "PG": [1, 4, 7, 10], "AAPL": [1, 4, 7, 10], "MSFT": [1, 4, 7, 10], "V": [1, 4, 7, 10],
            "SCHD": [2, 5, 8, 11], "VYM": [2, 5, 8, 11], "KO": [2, 5, 8, 11], "PEP": [2, 5, 8, 11], "JNJ": [2, 5, 8, 11], "CVX": [2, 5, 8, 11]
        }
        for r in pie_rows:
            ann_d = float(r.get("annual_dividend_dollars") or 0.0)
            if ann_d <= 0:
                continue
            freq = str(r.get("payout_frequency") or "Quarterly")
            sym = str(r.get("symbol") or "")
            if freq == "Monthly":
                p_m = ann_d / 12.0
                for m_idx in range(12):
                    monthly_distribution[m_idx] += p_m
            else:
                p_q = ann_d / 4.0
                c_months = cycle_map.get(sym, [2, 5, 8, 11])
                for m_idx in c_months:
                    monthly_distribution[m_idx] += p_q

        monthly_cash_flow_forecast = [
            {"month": month_names[i], "amount": round(monthly_distribution[i], 2)}
            for i in range(12)
        ]

        # ── Upcoming Dividend Events & Ex-Date Timeline (Stock Events) ──
        now_dt = datetime.datetime.now(NY_TZ)
        curr_month_idx = now_dt.month - 1
        upcoming_events = []
        for r in pie_rows:
            if r.get("shares", 0) <= 0:
                continue
            sym = r["symbol"]
            freq = str(r.get("payout_frequency") or "Quarterly")
            ann_d = float(r.get("annual_dividend_dollars") or 0.0)
            if freq == "Monthly":
                est_payout = round(ann_d / 12.0, 2)
                upcoming_events.append({
                    "symbol": sym,
                    "event_type": "PAYOUT",
                    "title": f"{sym} Monthly Dividend",
                    "amount": est_payout,
                    "frequency": "Monthly",
                    "badge": r.get("badge") or "💵 Monthly Cashflow",
                    "days_away": max(2, (15 - now_dt.day) % 30),
                    "notes": "Expected monthly distribution"
                })
            else:
                est_payout = round(ann_d / 4.0, 2)
                c_months = cycle_map.get(sym, [2, 5, 8, 11])
                future_m = [m for m in c_months if m >= curr_month_idx]
                next_m = future_m[0] if future_m else c_months[0]
                m_diff = (next_m - curr_month_idx) % 12
                days_est = max(4, m_diff * 30 + (22 - now_dt.day))
                upcoming_events.append({
                    "symbol": sym,
                    "event_type": "PAYOUT",
                    "title": f"{sym} Quarterly Dividend",
                    "amount": est_payout,
                    "frequency": "Quarterly",
                    "badge": r.get("badge") or "👑 Dividend Payout",
                    "days_away": days_est,
                    "notes": f"Q{((next_m // 3) + 1)} Projected Dividend"
                })
        upcoming_events.sort(key=lambda x: x["days_away"])

        # ── Institutional Dividend Safety & Health Scorecard (Simply Safe Dividends) ──
        kings_count = sum(1 for r in pie_rows if (r.get("div_growth_streak_yrs") or 0) >= 50 or "KING" in str(r.get("category") or ""))
        aristocrats_count = sum(1 for r in pie_rows if (r.get("div_growth_streak_yrs") or 0) >= 25)
        scores = []
        for r in pie_rows:
            streak = r.get("div_growth_streak_yrs") or 0
            if streak >= 50:
                s = 98.0
            elif streak >= 25:
                s = 93.0
            elif streak >= 10:
                s = 88.0
            elif r.get("asset_type") == "ETF":
                s = 91.0
            else:
                s = 79.0
            scores.append(s)
        avg_safety = round(sum(scores) / max(len(scores), 1), 1) if scores else 88.0
        safety_tier = "VERY_SAFE" if avg_safety >= 80 else ("SAFE" if avg_safety >= 60 else "BORDERLINE")

        catalog_cards = []
        for sym, c_meta in CURATED_ASSETS_CATALOG.items():
            snap = snapshots_map.get(sym) or self.get_enriched_asset_snapshot(sym, custom_meta)
            catalog_cards.append(
                {
                    **snap,
                    "in_user_pie": sym in targets,
                    "user_target_weight": float(targets.get(sym, 0.0)),
                }
            )

        total_unrealized_pnl = round(total_market_value - total_cost_basis, 2)
        total_unrealized_pct = round((total_unrealized_pnl / total_cost_basis) * 100.0, 2) if total_cost_basis > 0 else 0.0

        daily_div = round(total_annual_dividends / 365.0, 2)
        hourly_div = round(total_annual_dividends / 8760.0, 3)

        return {
            "success": True,
            "mode": mode,
            "summary": {
                "total_equity": round(buying_power + total_market_value, 2),
                "invested_market_value": round(total_market_value, 2),
                "total_cost_basis": round(total_cost_basis, 2),
                "buying_power": round(buying_power, 2),
                "unrealized_pnl": total_unrealized_pnl,
                "unrealized_pct": total_unrealized_pct,
                "annual_dividend_dollars": round(total_annual_dividends, 2),
                "monthly_dividend_dollars": round(total_annual_dividends / 12.0, 2),
                "daily_dividend_dollars": daily_div,
                "hourly_dividend_dollars": hourly_div,
                "portfolio_yield_pct": portfolio_yield_pct,
                "yield_on_cost_pct": portfolio_yoc_pct,
                "holdings_count": sum(1 for r in pie_rows if r["shares"] > 0),
                "target_positions_count": len(pie_rows),
                "dip_opportunities_count": sum(
                    1 for r in pie_rows if r["dip_status"] in ("STRONG_DIP_BUY", "DIP_BUY_ZONE")
                ),
                "snowball_1y": _project_snowball(1),
                "snowball_5y": _project_snowball(5),
                "snowball_10y": _project_snowball(10),
                "snowball_20y": _project_snowball(20),
                "snowball_30y": _project_snowball(30),
                "monthly_cash_flow_forecast": monthly_cash_flow_forecast,
                "upcoming_events": upcoming_events[:8],
                "safety_score": avg_safety,
                "safety_tier": safety_tier,
                "kings_count": kings_count,
                "aristocrats_count": aristocrats_count,
            },
            "config": cfg,
            "pie_holdings": pie_rows,
            "preset_baskets": PRESET_BASKETS,
            "curated_catalog": catalog_cards,
        }

    def execute_accumulation_buy(
        self,
        user_id: int,
        user_row: dict,
        symbol: Optional[str] = None,
        notional_dollars: float = 25.0,
        reason: str = "SMART_ACCUMULATOR",
    ) -> Dict[str, Any]:
        """
        Execute a fractional share buy for either:
        - A single specified `symbol`, OR
        - Distributed across the user's most underweight / highest dip-score portfolio pie holdings (`symbol=None` or `"PIE"`).
        """
        cfg = self.get_user_portfolio_config(user_id, user_row)
        custom_meta = cfg.get("custom_metadata") or {}
        mode = str(user_row.get("investments_trading_mode") or user_row.get("trading_mode") or "PAPER").upper()
        notional_dollars = max(1.0, float(notional_dollars or 10.0))

        allocations = []
        target_sym = str(symbol or "").upper().strip()
        if target_sym and target_sym not in ("PIE", "ALL", "AUTO"):
            snap = self.get_enriched_asset_snapshot(target_sym, custom_meta)
            allocations.append((target_sym, notional_dollars, snap))
        else:
            payload = self.build_dashboard_payload(user_id, user_row)
            candidates = payload.get("pie_holdings") or []
            if not candidates:
                return {"success": False, "error": "No target holdings configured in Portfolio Pie."}
            scored = sorted(
                candidates,
                key=lambda r: (
                    (r["target_weight_pct"] - r["actual_weight_pct"]) * 2.0 + (r["dip_score"] * 0.5)
                ),
                reverse=True,
            )
            top_picks = [r for r in scored if r["target_weight_pct"] > 0][:3] or scored[:1]
            weight_sum = sum(max(1.0, r["target_weight_pct"]) for r in top_picks)
            for r in top_picks:
                share_dollars = round(notional_dollars * (max(1.0, r["target_weight_pct"]) / weight_sum), 2)
                if share_dollars >= 1.0:
                    allocations.append((r["symbol"], share_dollars, r))

        executed_orders = []
        errors = []
        client = RobinhoodClientFactory.get_client(user_id, mode_override=mode)

        for sym, dollars, snap in allocations:
            price = float(snap.get("price") or 0.0)
            if price <= 0:
                continue
            shares = round(dollars / price, 6)
            if shares <= 0:
                continue

            res = client.place_stock_order(
                symbol=sym,
                action="BUY",
                shares=shares,
                order_type="MARKET",
            )
            if not res.get("success"):
                errors.append(res.get("error") or f"Failed to execute buy for {sym}")
                continue

            fill_price = float(res.get("filled_price") or price)
            fill_shares = round(float(res.get("shares") or shares), 6)
            actual_cost = round(float(res.get("total_cost") or (fill_shares * fill_price)), 2)
            now_str = datetime.datetime.now(NY_TZ).strftime("%Y-%m-%d %I:%M:%S %p ET")
            trade_id = res.get("order_id") or f"inv_acc_{int(time.time() * 1000)}_{sym}"

            div_yield = float(snap.get("dividend_yield_pct") or 0.0)
            reason_str = (
                f"{reason} | {sym} ({fill_shares:.4f} sh @ ${fill_price:.2f}) | "
                f"Yield: {div_yield:.2f}% | Dip Score: {snap.get('dip_score', 50):.0f}/100"
            )

            trade_record = {
                "id": trade_id,
                "user_id": user_id,
                "ticker": sym,
                "asset": "INVESTMENTS",
                "side": "BUY",
                "direction": "LONG",
                "count": fill_shares,
                "entry_price": fill_price,
                "status": "OPEN",
                "mode": mode,
                "pnl": 0.0,
                "probability_percent": float(snap.get("dip_score") or 75.0),
                "reason": reason_str,
                "trading_style": "DIVIDEND_LONGTERM",
                "signal_source": reason,
                "timestamp": now_str,
                "metadata": json.dumps(
                    {
                        "universe": "INVESTMENTS",
                        "vehicle": "STOCK",
                        "symbol": sym,
                        "shares": fill_shares,
                        "notional_dollars": actual_cost,
                        "dividend_yield_pct": div_yield,
                        "category": snap.get("category", "PORTFOLIO"),
                        "badge": snap.get("badge", ""),
                        "dip_score": snap.get("dip_score", 50.0),
                        "portfolio_builder": True,
                        "long_term_hold": True,
                        "order_id": res.get("order_id"),
                    }
                ),
            }
            TradeStore.insert_trade(user_id, trade_record)
            executed_orders.append(
                {
                    "trade_id": trade_id,
                    "symbol": sym,
                    "shares": fill_shares,
                    "filled_price": fill_price,
                    "notional_dollars": actual_cost,
                    "dividend_yield_pct": div_yield,
                }
            )

            last_buys = cfg.setdefault("last_symbol_buy_ts", {})
            last_buys[sym] = time.time()

        if executed_orders:
            cfg["last_dca_ts"] = time.time()
            self.save_user_portfolio_config(user_id, cfg)

        return {
            "success": len(executed_orders) > 0,
            "mode": mode,
            "executed": executed_orders,
            "total_invested": round(sum(o["notional_dollars"] for o in executed_orders), 2),
            "error": "; ".join(errors) if (not executed_orders and errors) else None,
        }

    def auto_invest_new_funds(
        self,
        user_id: int,
        user_row: dict,
        detected_new_funds: float,
        reason: str = "AUTO_INVEST_NEW_DEPOSIT",
    ) -> Dict[str, Any]:
        """
        Autonomous Deposit Detector & Weight Allocator:
        When a user deposits new cash into their Robinhood MCP account,
        this distributes the entire detected deposit across the portfolio pie according to
        the user's configured target weight percentages (pro-rata).
        """
        if detected_new_funds < 1.0:
            return {"success": False, "error": f"Detected funds (${detected_new_funds:.2f}) below $1 minimum threshold."}

        cfg = self.get_user_portfolio_config(user_id, user_row)
        targets: Dict[str, float] = cfg.get("targets") or {}
        if not targets:
            return {"success": False, "error": "No target holdings or weight percentages configured in portfolio."}

        total_weight = sum(max(0.0, float(w)) for w in targets.values())
        if total_weight <= 0:
            return {"success": False, "error": "Total target weight must be greater than 0%."}

        mode = str(user_row.get("investments_trading_mode") or user_row.get("trading_mode") or "PAPER").upper()
        client = RobinhoodClientFactory.get_client(user_id, mode_override=mode)
        custom_meta = cfg.get("custom_metadata") or {}

        executed_orders = []
        errors = []

        # Allocate each stock based strictly on user's target weight %
        for sym, weight in targets.items():
            if weight <= 0:
                continue
            sym_weight_pct = weight / total_weight
            sym_allocated_dollars = round(detected_new_funds * sym_weight_pct, 2)
            if sym_allocated_dollars < 1.0:
                continue

            snap = self.get_enriched_asset_snapshot(sym, custom_meta)
            price = float(snap.get("price") or 0.0)
            if price <= 0:
                continue

            shares = round(sym_allocated_dollars / price, 6)
            if shares <= 0:
                continue

            res = client.place_stock_order(
                symbol=sym,
                action="BUY",
                shares=shares,
                order_type="MARKET",
            )
            if not res.get("success"):
                errors.append(res.get("error") or f"Order failed for {sym}")
                continue

            fill_price = float(res.get("filled_price") or price)
            fill_shares = round(float(res.get("shares") or shares), 6)
            actual_cost = round(float(res.get("total_cost") or (fill_shares * fill_price)), 2)
            now_str = datetime.datetime.now(NY_TZ).strftime("%Y-%m-%d %I:%M:%S %p ET")
            trade_id = res.get("order_id") or f"inv_dep_{int(time.time() * 1000)}_{sym}"
            div_yield = float(snap.get("dividend_yield_pct") or 0.0)

            reason_str = (
                f"{reason} | {sym} ({fill_shares:.4f} sh @ ${fill_price:.2f}) | "
                f"Weight: {weight:.1f}% | Deposited Allocation: ${actual_cost:.2f}"
            )

            trade_record = {
                "id": trade_id,
                "user_id": user_id,
                "ticker": sym,
                "asset": "INVESTMENTS",
                "side": "BUY",
                "direction": "LONG",
                "count": fill_shares,
                "entry_price": fill_price,
                "status": "OPEN",
                "mode": mode,
                "pnl": 0.0,
                "probability_percent": float(snap.get("dip_score") or 75.0),
                "reason": reason_str,
                "trading_style": "DIVIDEND_LONGTERM",
                "signal_source": reason,
                "timestamp": now_str,
                "metadata": json.dumps(
                    {
                        "universe": "INVESTMENTS",
                        "vehicle": "STOCK",
                        "symbol": sym,
                        "shares": fill_shares,
                        "notional_dollars": actual_cost,
                        "dividend_yield_pct": div_yield,
                        "target_weight_pct": weight,
                        "category": snap.get("category", "PORTFOLIO"),
                        "portfolio_builder": True,
                        "auto_invested_from_deposit": True,
                        "order_id": res.get("order_id"),
                    }
                ),
            }
            TradeStore.insert_trade(user_id, trade_record)
            executed_orders.append(
                {
                    "trade_id": trade_id,
                    "symbol": sym,
                    "shares": fill_shares,
                    "filled_price": fill_price,
                    "notional_dollars": actual_cost,
                    "target_weight_pct": weight,
                }
            )

        if executed_orders:
            cfg["last_dca_ts"] = time.time()
            self.save_user_portfolio_config(user_id, cfg)

        logger.info(
            f"[PortfolioBuilder] Auto-Invested new funds for user #{user_id}: "
            f"${sum(o['notional_dollars'] for o in executed_orders):.2f} across {len(executed_orders)} target holdings."
        )

        return {
            "success": len(executed_orders) > 0,
            "mode": mode,
            "executed": executed_orders,
            "total_invested": round(sum(o["notional_dollars"] for o in executed_orders), 2),
            "errors": errors,
        }

    def get_ticker_research(self, symbol: str, user_id: int) -> Dict[str, Any]:
        """Full deep research on any stock or ETF: live price, yield, payout cycle, financials, history, and thesis."""
        sym = str(symbol or "").strip().upper()
        if not sym:
            return {"error": "Symbol required"}

        cfg = self.get_user_portfolio_config(user_id)
        targets = dict(cfg.get("targets") or {})
        snap = self.get_enriched_asset_snapshot(sym, cfg.get("custom_metadata") or {})

        import datetime, requests
        div_history = []
        payout_months = []
        payout_cycle_str = snap.get("payout_frequency", "Quarterly")
        high_52w = round(snap["price"] * 1.15, 2)
        low_52w = round(snap["price"] * 0.85, 2)

        try:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=1mo&range=2y&events=div%7Csplit"
            headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
            r = requests.get(url, headers=headers, timeout=3.5)
            if r.status_code == 200:
                res_data = r.json()["chart"]["result"][0]
                meta = res_data.get("meta", {})
                if meta.get("fiftyTwoWeekHigh"):
                    high_52w = float(meta["fiftyTwoWeekHigh"])
                if meta.get("fiftyTwoWeekLow"):
                    low_52w = float(meta["fiftyTwoWeekLow"])
                divs = res_data.get("events", {}).get("dividends", {})
                month_set = set()
                for ts, item in divs.items():
                    d_obj = datetime.datetime.fromtimestamp(int(ts), datetime.timezone.utc)
                    month_str = d_obj.strftime("%b")
                    month_set.add(month_str)
                    div_history.append({
                        "date": d_obj.strftime("%Y-%m-%d"),
                        "month": month_str,
                        "year": d_obj.year,
                        "amount": float(item.get("amount") or 0.0)
                    })
                div_history.sort(key=lambda x: x["date"], reverse=True)
                payout_months = list(month_set)
                if len(div_history) >= 10:
                    payout_cycle_str = "Monthly (12 Payouts / Yr)"
                elif payout_months:
                    payout_cycle_str = "Quarterly: " + ", ".join(sorted(payout_months))
        except Exception as e:
            logger.debug(f"[PortfolioBuilder] Yahoo research query note for {sym}: {e}")

        all_months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        active_payout_schedule = []
        is_monthly = "monthly" in payout_cycle_str.lower()
        for m in all_months:
            is_active = is_monthly or (m in payout_months)
            active_payout_schedule.append({"month": m, "pays": is_active})

        return {
            "success": True,
            "symbol": sym,
            "name": snap.get("name", sym),
            "asset_type": snap.get("asset_type", "STOCK"),
            "category": snap.get("category", "EQUITY"),
            "badge": snap.get("badge", "User Research"),
            "price": snap["price"],
            "change_pct": snap["change_pct"],
            "dividend_yield_pct": snap["dividend_yield_pct"],
            "annual_dividend_per_share": snap.get("annual_dividend_per_share", round(snap["price"] * snap["dividend_yield_pct"] / 100.0, 2)),
            "payout_frequency": payout_cycle_str,
            "div_growth_streak_yrs": snap.get("div_growth_streak_yrs", 0),
            "dip_score": snap["dip_score"],
            "dip_status": snap["dip_status"],
            "dip_label": snap["dip_label"],
            "support_level": snap["support_level"],
            "high_52w": high_52w,
            "low_52w": low_52w,
            "rsi": snap["rsi"],
            "superinvestors": snap.get("superinvestors", []),
            "thesis": snap.get("thesis", "High-conviction dividend & cash-flow compounder."),
            "in_user_pie": sym in targets,
            "user_target_weight": float(targets.get(sym, 0.0)),
            "payout_schedule": active_payout_schedule,
            "recent_dividends": div_history[:6],
        }

    def search_tickers(self, query: str, user_id: int) -> List[Dict[str, Any]]:
        """
        Instant search across curated dividend/superinvestor assets, popular US tickers,
        and live Yahoo Finance fallback. Returns top 8 enriched results with live quote and in_pie state.
        """
        q = (query or "").strip().upper()
        cfg = self.get_user_portfolio_config(user_id)
        current_targets = set(dict(cfg.get("targets") or {}).keys())

        POPULAR_US_TICKERS: Dict[str, Dict[str, Any]] = {
            "NVDA": {"name": "NVIDIA Corporation", "category": "AI & SEMICONDUCTORS", "dividend_yield_pct": 0.03},
            "TSLA": {"name": "Tesla, Inc.", "category": "EV & ROBOTICS", "dividend_yield_pct": 0.0},
            "PLTR": {"name": "Palantir Technologies Inc.", "category": "ENTERPRISE AI", "dividend_yield_pct": 0.0},
            "AMD": {"name": "Advanced Micro Devices, Inc.", "category": "AI & SEMICONDUCTORS", "dividend_yield_pct": 0.0},
            "META": {"name": "Meta Platforms, Inc.", "category": "TECH_LEADER", "dividend_yield_pct": 0.35},
            "NFLX": {"name": "Netflix, Inc.", "category": "CONSUMER TECH", "dividend_yield_pct": 0.0},
            "VOO": {"name": "Vanguard S&P 500 ETF", "category": "CORE INDEX ETF", "dividend_yield_pct": 1.25},
            "SPY": {"name": "SPDR S&P 500 ETF Trust", "category": "CORE INDEX ETF", "dividend_yield_pct": 1.22},
            "QQQ": {"name": "Invesco QQQ Trust (Nasdaq 100)", "category": "TECH INDEX ETF", "dividend_yield_pct": 0.58},
            "MAIN": {"name": "Main Street Capital Corporation", "category": "MONTHLY BDC", "dividend_yield_pct": 6.85},
            "VICI": {"name": "VICI Properties Inc.", "category": "EXPERIENTIAL REIT", "dividend_yield_pct": 5.48},
            "STAG": {"name": "STAG Industrial, Inc.", "category": "MONTHLY REIT", "dividend_yield_pct": 4.15},
            "JPM": {"name": "JPMorgan Chase & Co.", "category": "FINANCIAL GIANT", "dividend_yield_pct": 2.15},
            "WMT": {"name": "Walmart Inc.", "category": "CONSUMER DEFENSIVE", "dividend_yield_pct": 1.02},
            "LLY": {"name": "Eli Lilly and Company", "category": "BIOPHARMA & GLP-1", "dividend_yield_pct": 0.65},
            "AVGO": {"name": "Broadcom Inc.", "category": "AI & NETWORKING", "dividend_yield_pct": 1.28},
            "HD": {"name": "The Home Depot, Inc.", "category": "RETAIL COMPOUNDER", "dividend_yield_pct": 2.25},
            "SOFI": {"name": "SoFi Technologies, Inc.", "category": "FINTECH", "dividend_yield_pct": 0.0},
            "HOOD": {"name": "Robinhood Markets, Inc.", "category": "FINTECH", "dividend_yield_pct": 0.0},
            "COIN": {"name": "Coinbase Global, Inc.", "category": "CRYPTO ECONOMY", "dividend_yield_pct": 0.0},
            "MSTR": {"name": "MicroStrategy Incorporated", "category": "BITCOIN TREASURY", "dividend_yield_pct": 0.0},
        }

        all_local = {**CURATED_ASSETS_CATALOG, **POPULAR_US_TICKERS}
        matched_symbols: List[Dict[str, Any]] = []

        if not q:
            trending = ["NVDA", "AAPL", "MSFT", "SCHD", "O", "VOO", "KO", "COST", "TSLA", "PLTR"]
            for sym in trending:
                info = all_local.get(sym, {})
                matched_symbols.append({
                    "symbol": sym,
                    "name": info.get("name") or sym,
                    "category": info.get("category") or "CORE",
                    "dividend_yield_pct": float(info.get("dividend_yield_pct") or 0.0),
                    "in_pie": sym in current_targets,
                })
        else:
            for sym, info in all_local.items():
                name = info.get("name") or ""
                score = 0
                if sym == q:
                    score = 100
                elif sym.startswith(q):
                    score = 80
                elif q in sym:
                    score = 60
                elif q.lower() in name.lower():
                    score = 50
                if score > 0:
                    matched_symbols.append({
                        "symbol": sym,
                        "name": name,
                        "category": info.get("category") or "CORE",
                        "dividend_yield_pct": float(info.get("dividend_yield_pct") or 0.0),
                        "score": score,
                        "in_pie": sym in current_targets,
                    })

            matched_symbols.sort(key=lambda x: x.get("score", 0), reverse=True)

            if len(matched_symbols) < 4 and len(q) >= 2:
                import urllib.parse, urllib.request
                try:
                    url = f"https://query2.finance.yahoo.com/v1/finance/search?q={urllib.parse.quote(q)}&quotesCount=8&newsCount=0"
                    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=2.0) as resp:
                        data = json.loads(resp.read().decode())
                        existing_syms = {m["symbol"] for m in matched_symbols}
                        for item in data.get("quotes", []):
                            sym = str(item.get("symbol", "")).upper()
                            qtype = str(item.get("quoteType", "")).upper()
                            if qtype in ("EQUITY", "ETF") and not any(x in sym for x in [".TO", ".L", ".DE", ".PA", "="]):
                                if sym not in existing_syms:
                                    matched_symbols.append({
                                        "symbol": sym,
                                        "name": item.get("shortname") or item.get("longname") or sym,
                                        "category": "ETF" if qtype == "ETF" else "EQUITY",
                                        "dividend_yield_pct": 0.0,
                                        "score": 40,
                                        "in_pie": sym in current_targets,
                                    })
                                    existing_syms.add(sym)
                except Exception as _e:
                    logger.debug(f"[PortfolioBuilder] Yahoo search error: {_e}")

        top_results = matched_symbols[:8]
        try:
            syms_to_quote = [r["symbol"] for r in top_results]
            quotes = get_live_stock_quotes_batch(syms_to_quote)
            for r in top_results:
                q_data = quotes.get(r["symbol"]) or {}
                r["price"] = float(q_data.get("price") or q_data.get("last") or 0.0)
                r["change_pct"] = float(q_data.get("change_pct") or 0.0)
                if not r.get("dividend_yield_pct") and q_data.get("dividend_yield_pct"):
                    r["dividend_yield_pct"] = float(q_data.get("dividend_yield_pct") or 0.0)
        except Exception as _e:
            logger.debug(f"[PortfolioBuilder] Quote enrichment error: {_e}")

        return top_results


_portfolio_builder_instance: Optional[PortfolioBuilderEngine] = None
_pb_lock = threading.Lock()


def get_portfolio_builder() -> PortfolioBuilderEngine:
    global _portfolio_builder_instance
    with _pb_lock:
        if _portfolio_builder_instance is None:
            _portfolio_builder_instance = PortfolioBuilderEngine()
        return _portfolio_builder_instance
