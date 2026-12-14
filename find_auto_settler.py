with open('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/sports_engine/ladder_manager.py', 'r', encoding='utf-8') as f:
    for idx, line in enumerate(f, 1):
        if any(k in line for k in ['SETTLED_LOSS', 'combo_', 'current_step']):
            print(f"L{idx}: {line.strip()[:100]}")
