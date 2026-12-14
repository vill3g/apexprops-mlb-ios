import sys
sys.path.insert(0, r"C:\Users\Vill3\Desktop\kalshi-ai-trader")

from backend.btc.ml_ensemble import HAS_CATBOOST
print(f"CatBoost integration status: HAS_CATBOOST = {HAS_CATBOOST}")
