import sys
sys.path.insert(0, r"C:\Users\Vill3\Desktop\kalshi-ai-trader")

import time
from backend.core.registry import get_auto_executor
from backend.database.models import get_all_active_users

users = get_all_active_users()
print(f"Loaded {len(users)} users.")
for u in users:
    print(f"User {u['id']} ({u['username']}): universe={u.get('trading_universe')} ai_enabled={u.get('ai_enabled')} EIT={u.get('gemini_every_interval_enabled')}")

ae = get_auto_executor("BTC")
print(f"\nTesting BTC evaluate_and_execute_saas_users execution cycle:")
try:
    ae.evaluate_and_execute_saas_users()
    print("Execution cycle completed without crashing.")
except Exception as e:
    import traceback
    traceback.print_exc()
