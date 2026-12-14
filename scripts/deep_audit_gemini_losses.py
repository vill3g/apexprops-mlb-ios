# scripts/deep_audit_gemini_losses.py
import sqlite3
import json
import re
from pathlib import Path
from collections import Counter, defaultdict

base = Path(r"C:\Users\Vill3\Desktop\kalshi-ai-trader")
db_path = base / "backend" / "data" / "users.db"

conn = sqlite3.connect(db_path)
conn.row_factory = sqlite3.Row
cur = conn.cursor()

sql = """
SELECT id, user_id, ticker, side, entry_price, exit_price, count, pnl, status, mode, 
       trading_style, signal_source, timestamp, settled_at, reason, exit_reason, ml_reasoning, raw_json
FROM trades
WHERE lower(trading_style) LIKE '%gemini%' 
   OR lower(signal_source) LIKE '%gemini%' 
   OR lower(reason) LIKE '%gemini%'
   OR lower(ml_reasoning) LIKE '%gemini%'
   OR lower(raw_json) LIKE '%gemini%'
ORDER BY id DESC
"""

rows = cur.execute(sql).fetchall()

losses = []
wins = []

for r in rows:
    status_str = (r['status'] or '').upper()
    pnl = float(r['pnl'] or 0)
    entry_p = float(r['entry_price'] or 0)
    exit_p = float(r['exit_price']) if r['exit_price'] is not None else None
    
    if status_str == 'OPEN':
        continue
        
    is_win = ('WIN' in status_str) or (pnl > 0) or (exit_p is not None and exit_p > entry_p) or (exit_p is not None and exit_p >= 0.99)
    if is_win:
        wins.append(r)
    else:
        losses.append(r)

print(f"Total Closed Gemini Trades: {len(wins) + len(losses)}")
print(f"Wins: {len(wins)}, Losses: {len(losses)}")

# 1. Losses by Asset
asset_counter = Counter()
side_counter = Counter()
entry_price_buckets = Counter()
exit_reasons = Counter()
user_counter = Counter()
mode_counter = Counter()

price_below_40 = 0
price_40_to_60 = 0
price_60_to_80 = 0
price_above_80 = 0

sample_losses_data = []

for r in losses:
    tk = r['ticker'] or ''
    asset = 'BTC' if 'BTC' in tk else ('ETH' if 'ETH' in tk else ('SOL' if 'SOL' in tk else ('DOGE' if 'DOGE' in tk else 'OTHER')))
    asset_counter[asset] += 1
    side_counter[r['side']] += 1
    user_counter[r['user_id']] += 1
    mode_counter[r['mode']] += 1
    
    ex = r['exit_reason'] or 'NONE'
    # Simplify exit reason
    if 'STOP_LOSS' in ex:
        ex_cat = 'STOP_LOSS'
    elif 'SETTLEMENT' in ex:
        ex_cat = 'SETTLEMENT (EXPIRED $0.00)'
    elif 'TRAILING' in ex:
        ex_cat = 'TRAILING_STOP'
    else:
        ex_cat = ex
    exit_reasons[ex_cat] += 1
    
    ep = float(r['entry_price'] or 0)
    if ep < 0.40:
        price_below_40 += 1
        b = '< $0.40'
    elif ep <= 0.60:
        price_40_to_60 += 1
        b = '$0.40 - $0.60'
    elif ep <= 0.80:
        price_60_to_80 += 1
        b = '$0.61 - $0.80'
    else:
        price_above_80 += 1
        b = '> $0.80'
    entry_price_buckets[b] += 1

    # Parse raw_json or ml_reasoning
    rj = {}
    if r['raw_json']:
        try:
            rj = json.loads(r['raw_json'])
        except:
            pass
            
    sample_losses_data.append({
        'id': r['id'],
        'user': r['user_id'],
        'mode': r['mode'],
        'ticker': r['ticker'],
        'side': r['side'],
        'entry_price': ep,
        'exit_price': r['exit_price'],
        'pnl': float(r['pnl'] or 0),
        'exit_reason': r['exit_reason'],
        'reason': r['reason'],
        'ml_reasoning': r['ml_reasoning'],
        'raw_json': rj
    })

print("\n--- LOSS METRICS ---")
print("Losses by Asset:", dict(asset_counter))
print("Losses by Side:", dict(side_counter))
print("Losses by Entry Price Bucket:", dict(entry_price_buckets))
print("Losses by Exit Category:", dict(exit_reasons))
print("Losses by Mode:", dict(mode_counter))

# Compare with Win metrics
win_price_buckets = Counter()
win_side_counter = Counter()
win_asset_counter = Counter()

for r in wins:
    tk = r['ticker'] or ''
    asset = 'BTC' if 'BTC' in tk else ('ETH' if 'ETH' in tk else ('SOL' if 'SOL' in tk else ('DOGE' if 'DOGE' in tk else 'OTHER')))
    win_asset_counter[asset] += 1
    win_side_counter[r['side']] += 1
    ep = float(r['entry_price'] or 0)
    if ep < 0.40:
        b = '< $0.40'
    elif ep <= 0.60:
        b = '$0.40 - $0.60'
    elif ep <= 0.80:
        b = '$0.61 - $0.80'
    else:
        b = '> $0.80'
    win_price_buckets[b] += 1

print("\n--- WIN METRICS ---")
print("Wins by Asset:", dict(win_asset_counter))
print("Wins by Side:", dict(win_side_counter))
print("Wins by Entry Price Bucket:", dict(win_price_buckets))

# Win rates per bucket
print("\n--- WIN RATE BY ENTRY PRICE BUCKET ---")
for b in ['< $0.40', '$0.40 - $0.60', '$0.61 - $0.80', '> $0.80']:
    w = win_price_buckets[b]
    l = entry_price_buckets[b]
    tot = w + l
    wr = (w / tot * 100) if tot > 0 else 0
    print(f"  {b:15}: {w} Wins / {l} Losses -> {wr:.1f}% Win Rate (Total: {tot})")

# Let's inspect detailed reasoning in losses
print("\n--- DETAILED REASONING PATTERNS IN LOSSES ---")
with_reasoning = [x for x in sample_losses_data if x['ml_reasoning'] or (x['raw_json'] and any(k in x['raw_json'] for k in ['gemini_reasoning', 'debate_verdict', 'reasoning']))]
print(f"Losses with recorded AI reasoning: {len(with_reasoning)}")

for i, x in enumerate(with_reasoning[:10]):
    print(f"\n--- Loss Sample #{i+1} ({x['ticker']} - {x['side']} @ ${x['entry_price']}) ---")
    print(f"Pnl: ${x['pnl']} | Exit: {x['exit_price']} | Exit Reason: {x['exit_reason']}")
    if x['ml_reasoning']:
        print(f"ML Reasoning:\n{x['ml_reasoning'][:400]}")
    if x['raw_json']:
        for k in ['gemini_reasoning', 'debate_verdict', 'confidence', 'strike', 'spot', 'market_price', 'indicators']:
            if k in x['raw_json']:
                print(f"  {k}: {str(x['raw_json'][k])[:300]}")
