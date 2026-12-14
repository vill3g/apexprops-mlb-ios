"""
Crypto News Sentiment Engine & Historical Price Correlation
Fetches real-time crypto news, computes NLP sentiment scores, 
and correlates historical news catalysts with 15m BTC price impact.
"""

import json
import logging
import os
import threading
import time
from typing import Any, Dict, List, Optional

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

try:
    from transformers import pipeline
except ImportError:
    pipeline = None

_FINBERT_PIPELINE = None
_FINBERT_LOCK = threading.Lock()

def _get_finbert():
    global _FINBERT_PIPELINE
    if pipeline is None:
        return None
    with _FINBERT_LOCK:
        if _FINBERT_PIPELINE is None:
            logger.info("[FinBERT] Loading mrm8488/distilroberta model. This runs completely offline...")
            try:
                # Specify device=-1 for CPU, or check torch.cuda.is_available() for GPU
                import torch
                device = 0 if torch.cuda.is_available() else -1
                _FINBERT_PIPELINE = pipeline("sentiment-analysis", model="mrm8488/distilroberta-finetuned-financial-news-sentiment-analysis", device=device)
            except Exception as e:
                logger.error(f"[FinBERT] Failed to load model: {e}")
                return None
    return _FINBERT_PIPELINE


logger = logging.getLogger(__name__)

_session = requests.Session()
_adapter = HTTPAdapter(pool_connections=10, pool_maxsize=20, max_retries=Retry(total=2, backoff_factor=0.2))
_session.mount("https://", _adapter)
_session.mount("http://", _adapter)

# High-Impact Keyword Weighting Dictionary
BULLISH_KEYWORDS = {
    "etf approval": 2.5, "rate cut": 2.0, "cpi lower": 1.8, "sec dismissal": 2.0,
    "microstrategy": 1.5, "institutional": 1.5, "reserve currency": 2.0,
    "adoption": 1.2, "bullish": 1.0, "sovereign buy": 2.2, "breakout": 1.2,
    "record high": 1.5, "inflow": 1.4, "halving": 1.3, "partnership": 1.1
}

BEARISH_KEYWORDS = {
    "sec lawsuit": 2.5, "rate hike": 2.0, "cpi higher": 1.8, "hack": 2.5,
    "exploit": 2.2, "insolvency": 2.5, "ban": 2.0, "tether investigation": 2.2,
    "dump": 1.5, "liquidation": 1.6, "bearish": 1.0, "outflow": 1.4,
    "crackdown": 1.8, "bankruptcy": 2.5, "subpoena": 1.9
}

import threading

_NEWS_CACHE = None
_NEWS_CACHE_TIME = 0.0
CACHE_TTL = 120.0  # 2 minutes
_news_lock = threading.Lock()

def analyze_headline_sentiment(title: str) -> Dict[str, Any]:
    # S8: Disable heavy 300+ MB FinBERT transformer by default for 15m headlines;
    # fast keyword sentiment runs in <0.1ms and Gemini veto reads raw headlines directly.
    use_finbert = os.getenv("ENABLE_FINBERT_NLP", "0").strip().lower() in ("1", "true", "yes")

    if use_finbert:
        nlp_model = _get_finbert()
        if nlp_model:
            try:
                res = nlp_model(title)
                # [{'label': 'positive', 'score': 0.85}]
                if res and isinstance(res, list) and len(res) > 0:
                    label = res[0]['label']
                    conf = res[0]['score']
                    
                    if label == "positive":
                        score = conf
                        sentiment = "BULLISH"
                    elif label == "negative":
                        score = -conf
                        sentiment = "BEARISH"
                    else:
                        score = 0.0
                        sentiment = "NEUTRAL"
                    
                    # IMPORTANT: Scale down the Deep Learning logits so we don't shock the old XGBoost model.
                    # The old keyword model maxed out around 0.25. 
                    score = score * 0.25
                        
                    return {
                        "title": title,
                        "score": round(score, 3),
                        "raw_score": round(score, 2),
                        "keywords": [f"FinBERT:{label}"],
                        "sentiment": sentiment
                    }
            except Exception as e:
                logger.warning(f"[FinBERT] Inference failed on '{title}', falling back to keyword logic. Error: {e}")

    # FALLBACK to Keyword logic
    text = title.lower()
    score = 0.0
    matched_keywords = []

    for kw, weight in BULLISH_KEYWORDS.items():
        if kw in text:
            score += weight
            matched_keywords.append(f"+{kw}")

    for kw, weight in BEARISH_KEYWORDS.items():
        if kw in text:
            score -= weight
            matched_keywords.append(f"-{kw}")

    # Normalize score between -1.0 and +1.0
    normalized_score = max(-1.0, min(1.0, score / 4.0))

    return {
        "title": title,
        "score": round(normalized_score, 3),
        "raw_score": round(score, 2),
        "keywords": matched_keywords,
        "sentiment": "BULLISH" if normalized_score > 0.15 else ("BEARISH" if normalized_score < -0.15 else "NEUTRAL")
    }

_RSS_FEEDS = [
    ("Cointelegraph", "https://cointelegraph.com/rss"),
    ("TheBlock", "https://www.theblock.co/rss.xml"),
]
_CRYPTO_KEYWORDS = ("bitcoin", "btc", "crypto")


def _rss_titles(xml_text: str) -> List[str]:
    """Titles of the <item>s in an RSS feed (handles CDATA and HTML entities)."""
    import html
    import re
    titles = []
    for item in re.findall(r"<item>(.*?)</item>", xml_text, flags=re.S):
        m = re.search(r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", item, flags=re.S)
        if m:
            titles.append(html.unescape(m.group(1)).strip())
    return [t for t in titles if t]


def fetch_crypto_news() -> List[Dict[str, Any]]:
    """
    Fetches real-time crypto headlines from CryptoPanic and CoinGecko public APIs.
    """
    global _NEWS_CACHE, _NEWS_CACHE_TIME
    now = time.time()
    with _news_lock:
        if _NEWS_CACHE is not None and (now - _NEWS_CACHE_TIME) < CACHE_TTL:
            return list(_NEWS_CACHE)

    news_items = []
    # S8: Dropped dead CryptoPanic auth_token=free endpoint; read reliable public crypto RSS feeds directly.
    for source, url in _RSS_FEEDS:
        try:
            res = _session.get(url, timeout=3.5)
            if not res.ok:
                continue
            for title in _rss_titles(res.text)[:10]:
                if any(k in title.lower() for k in _CRYPTO_KEYWORDS):
                    parsed = analyze_headline_sentiment(title)
                    parsed["source"] = source
                    news_items.append(parsed)
        except Exception as e:
            logger.warning(f"[NewsFetcher] {source} RSS fetch failed: {e}")

    # 3. Fallback: Synthetic News Sentiment Baseline if APIs rate-limited
    if not news_items:
        news_items = [{
            "title": "Bitcoin Market Consolidation Underway",
            "score": 0.0,
            "raw_score": 0.0,
            "keywords": [],
            "sentiment": "NEUTRAL",
            "source": "Baseline"
        }]

    with _news_lock:
        _NEWS_CACHE = list(news_items)
        _NEWS_CACHE_TIME = now
    return news_items

def get_news_sentiment_summary() -> Dict[str, Any]:
    """
    Returns aggregated news sentiment score, dominant bias, and top news catalysts.
    """
    news = fetch_crypto_news()
    if not news:
        return {"sentiment_score": 0.0, "bias": "NEUTRAL", "catalysts": [], "top_headline": ""}

    scores = [item["score"] for item in news]
    avg_score = sum(scores) / len(scores) if scores else 0.0
    
    # Find most impactful headlines
    sorted_news = sorted(news, key=lambda x: abs(x["score"]), reverse=True)
    top = sorted_news[0] if sorted_news else news[0]

    catalysts = []
    for item in sorted_news[:3]:
        if abs(item["score"]) > 0.1:
            tag = "🚀" if item["score"] > 0 else "⚠️"
            catalysts.append(f"{tag} News: {item['title'][:65]}... ({item['sentiment']})")

    bias = "BULLISH" if avg_score > 0.1 else ("BEARISH" if avg_score < -0.1 else "NEUTRAL")

    return {
        "sentiment_score": round(avg_score, 3),
        "bias": bias,
        "catalysts": catalysts,
        "top_headline": top["title"],
        "headline_count": len(news)
    }

def correlate_news_with_price_action(df_candles: Any, news_list: Optional[List[Dict[str, Any]]] = None) -> float:
    """
    Correlates news sentiment against 15m price movement immediately following news.
    Returns news impact weight multiplier.
    """
    summary = get_news_sentiment_summary()
    score = summary["sentiment_score"]
    
    # If candle data available, verify if price movement confirmed news sentiment
    if df_candles is not None and len(df_candles) >= 2:
        try:
            last_close = float(df_candles.iloc[-1]["close"])
            prev_close = float(df_candles.iloc[-2]["close"])
            if prev_close == 0:
                return score
            price_chg = (last_close - prev_close) / prev_close
            
            # If news score matches price movement direction, increase weight multiplier
            if (score > 0 and price_chg > 0) or (score < 0 and price_chg < 0):
                return round(score * 1.25, 3)
        except Exception as _e:
            logger.debug(f"[News] Price confirmation failed: {_e}")
            
    return score

_bg_thread_started = False

def _background_news_updater():
    while True:
        try:
            # Force a fresh fetch by temporarily overriding TTL logic
            global _NEWS_CACHE_TIME
            _NEWS_CACHE_TIME = 0.0
            fetch_crypto_news()
        except Exception:
            pass
        time.sleep(115) # Refresh every ~2 minutes

def start_news_background_task():
    global _bg_thread_started
    if not _bg_thread_started:
        t = threading.Thread(target=_background_news_updater, daemon=True)
        t.start()
        _bg_thread_started = True

start_news_background_task()
