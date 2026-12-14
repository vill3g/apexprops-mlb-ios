import sqlite3
import json

conn = sqlite3.connect("backend/data/users.db")
c = conn.cursor()
c.execute("""
    UPDATE users 
    SET trading_mode='LIVE', 
        crypto_trading_mode='LIVE', 
        trade_size_dollars=1.50, 
        paper_trade_size_dollars=25.0, 
        auto_force_trade=1, 
        pure_ai_mode=1, 
        gemini_every_interval_enabled=1,
        ai_enabled=1
    WHERE id=7
""")
conn.commit()
conn.close()

# Also sync backend/data/users/7/trading_config.json
cfg_path = "backend/data/users/7/trading_config.json"
try:
    with open(cfg_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    cfg["mode"] = "LIVE"
    cfg["trading_mode"] = "LIVE"
    cfg["crypto_trading_mode"] = "LIVE"
    if "ai_settings" in cfg:
        cfg["ai_settings"]["trade_size_dollars"] = 1.50
        cfg["ai_settings"]["auto_force_trade"] = True
        cfg["ai_settings"]["dryRun"] = False
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    print("User 7 database & JSON synced to LIVE mode cleanly.")
except Exception as e:
    print(f"Error updating config JSON: {e}")
