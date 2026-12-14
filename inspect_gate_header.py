import re

gate_file = 'C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/btc/gemini_15m_gate.py'
with open(gate_file, 'r', encoding='utf-8') as f:
    code = f.read()

# Let's inspect what lines 4295 to 4375 look like in code
sub_str = code[code.find('if allow_pass:'):code.find('prompt = f"""You are')]
print("Original header block length:", len(sub_str))
print("Preview:", repr(sub_str[:300]))
