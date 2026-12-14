with open(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\btc\council_arbiter.py', 'r', encoding='utf-8') as f:
    lines = f.readlines()

for i in range(480, 486):
    safe = lines[i].encode('ascii', errors='backslashreplace').decode('ascii')
    print(f"{i+1}: {repr(safe)}")
