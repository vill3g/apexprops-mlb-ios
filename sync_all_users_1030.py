import sys, os, sqlite3, json, itertools, time, uuid
sys.path.insert(0, os.path.abspath("C:/Users/Vill3/Desktop/kalshi-ai-trader"))
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from backend.engine.kalshi_market_cache import DB_PATH

kconn = sqlite3.connect(DB_PATH)
kconn.row_factory = sqlite3.Row

km_rows = kconn.execute("""
    SELECT ticker, event_ticker, series_ticker, title, yes_sub_title, no_sub_title, yes_bid, yes_ask, no_bid, no_ask, close_time, expected_expiration_time
    FROM kalshi_markets
    WHERE status IN ('active', 'open')
      AND (
          (yes_ask >= 0.88 AND yes_ask <= 0.94) OR
          (no_ask >= 0.88 AND no_ask <= 0.94)
      )
""").fetchall()

tonight_1030_cands = []
seen_tk = set()
for r in km_rows:
    tk = r["ticker"]
    if tk in seen_tk: continue
    seen_tk.add(tk)
    tk_u = tk.upper()
    if any(q in tk_u for q in ("1H", "1P", "2P", "3P", "1Q", "2Q", "3Q", "4Q")): continue
    if any(fi in tk_u for fi in ("NASDAQ", "INX", "SP500", "BTC", "ETH", "SOL", "USD", "GOLD", "FED", "CPI", "WINS")): continue
    
    side = "YES" if (0.88 <= (r["yes_ask"] or 0) <= 0.94) else "NO"
    price = float(r["yes_ask"] if side == "YES" else r["no_ask"])
    sub = r["yes_sub_title"] if side == "YES" else (r["no_sub_title"] or f"NO {r['title']}")
    
    exp_str = r["expected_expiration_time"] or r["close_time"]
    try:
        exp_dt = datetime.fromisoformat(exp_str.replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
    except: continue
    
    is_ufc = "UFC" in tk_u
    dur_hrs = 2.0 if is_ufc else (3.0 if any(fb in tk_u for fb in ("NFL", "NCAAF")) else (2.5 if any(b in tk_u for b in ("NBA", "NHL", "MLB")) else 2.0))
    ct_dt = exp_dt - timedelta(hours=dur_hrs)
    
    # Strictly starting at 22:30 ET (10:30 PM ET) tonight or up to 00:30 AM
    if datetime(2026, 11, 7, 22, 30, tzinfo=ZoneInfo("America/New_York")) <= ct_dt <= datetime(2026, 11, 8, 1, 0, tzinfo=ZoneInfo("America/New_York")):
        sport = str(r["series_ticker"] or "SPORTS").replace("KX", "").replace("TOTAL", "").replace("SPREAD", "").replace("GAME", "")
        tonight_1030_cands.append({
            "ticker": tk,
            "event_ticker": r["event_ticker"] or tk,
            "sport": sport or "SPORTS",
            "team": sub or r["title"],
            "side": side,
            "price": round(price, 2),
            "odds_pct": int(round(price * 100)),
            "confidence": round(price * 100.0, 1),
            "historical_hit_rate": 90.0,
            "line": sub,
            "matchup": r["title"] or tk,
            "start_time": ct_dt.isoformat(),
            "start_time_iso": ct_dt.isoformat(),
            "start_dt": ct_dt,
            "est_end_dt": exp_dt.isoformat(),
            "end_dt": exp_dt,
            "status": "PENDING",
            "game_key": r["event_ticker"] or tk
        })

kconn.close()
print(f"Found {len(tonight_1030_cands)} props starting at >= 10:30 PM ET tonight across {len(set(c['game_key'] for c in tonight_1030_cands))} unique games.")
