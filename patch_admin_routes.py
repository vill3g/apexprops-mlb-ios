with open(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\auth\admin_routes.py', 'r', encoding='utf-8') as f:
    text = f.read()

text = text.replace(
    'gemini_every_interval_enabled: Optional[bool] = None',
    'gemini_every_interval_enabled: Optional[bool] = None\n    ai_dynamic_exits_enabled: Optional[bool] = None'
)

text = text.replace(
    '"gemini_every_interval_enabled": bool(u.get("gemini_every_interval_enabled", 0)),',
    '"gemini_every_interval_enabled": bool(u.get("gemini_every_interval_enabled", 0)),\n            "ai_dynamic_exits_enabled": bool(u.get("ai_dynamic_exits_enabled", 1)),'
)

text = text.replace(
    '"gemini_every_interval_enabled", "eit_pullback_sniper_enabled",',
    '"gemini_every_interval_enabled", "ai_dynamic_exits_enabled", "eit_pullback_sniper_enabled",'
)

text = text.replace(
    'if payload.gemini_every_interval_enabled is not None:\n            new_settings["gemini_every_interval_enabled"] = bool(payload.gemini_every_interval_enabled)',
    'if payload.gemini_every_interval_enabled is not None:\n            new_settings["gemini_every_interval_enabled"] = bool(payload.gemini_every_interval_enabled)\n        if payload.ai_dynamic_exits_enabled is not None:\n            new_settings["ai_dynamic_exits_enabled"] = bool(payload.ai_dynamic_exits_enabled)'
)

with open(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\auth\admin_routes.py', 'w', encoding='utf-8') as f:
    f.write(text)

print("Updated backend/auth/admin_routes.py successfully!")
