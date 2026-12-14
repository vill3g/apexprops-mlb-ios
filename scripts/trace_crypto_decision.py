import sys
import logging
sys.path.insert(0, r"C:\Users\Vill3\Desktop\kalshi-ai-trader")

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

from backend.core.registry import get_auto_executor

ae = get_auto_executor("BTC")
ae.evaluate_and_execute_saas_users()
