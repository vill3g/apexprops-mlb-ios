import sqlite3
import json
import sys
sys.path.insert(0, r'C:\Users\Vill3\Desktop\kalshi-ai-trader')

conn = sqlite3.connect(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\users.db')
c = conn.cursor()
c.execute("SELECT raw_json FROM trades WHERE id = 'd985083e-06d6-4962-9373-3aa1066afee2'")
rj = json.loads(c.fetchone()[0])

from backend.btc.auto_executor.remediations import evaluate_ai_dynamic_exits

# Test 1: Current condition (Trade in green at 0.76 with peak 0.79, trailing floor is 0.72)
res1 = evaluate_ai_dynamic_exits(
    trade=rj,
    current_bid=0.76,
    current_ask=0.78,
    spot_price=2133.0,
    strike_price=2135.14,
    seconds_left=420,
    asset='ETH',
    max_seen_bid=0.79,
    trade_age_seconds=220.0
)
print("Test 1 (Normal in-flight profit holding above floor):", res1)

# Test 2: If price drops below the ratchet floor (e.g. drops to 0.71 after peaking at 0.79)
res2 = evaluate_ai_dynamic_exits(
    trade=rj,
    current_bid=0.71,
    current_ask=0.73,
    spot_price=2133.0,
    strike_price=2135.14,
    seconds_left=420,
    asset='ETH',
    max_seen_bid=0.79,
    trade_age_seconds=240.0
)
print("Test 2 (Profit ratchet triggers on rollback to 0.71):", res2)

# Test 3: If price surges to 0.88+ deep ITM
res3 = evaluate_ai_dynamic_exits(
    trade=rj,
    current_bid=0.89,
    current_ask=0.91,
    spot_price=2130.0,
    strike_price=2135.14,
    seconds_left=300,
    asset='ETH',
    max_seen_bid=0.89,
    trade_age_seconds=300.0
)
print("Test 3 (Deep ITM Hold to 100c):", res3)
