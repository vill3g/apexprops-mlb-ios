import glob, os

for f in glob.glob('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/**/*.py', recursive=True):
    try:
        with open(f, 'r', encoding='utf-8', errors='ignore') as fp:
            c = fp.read()
            if 'settle_step' in c or 'SETTLED_LOSS' in c or 'combo_' in c:
                rel = os.path.relpath(f, 'C:/Users/Vill3/Desktop/kalshi-ai-trader')
                for idx, l in enumerate(c.splitlines(), 1):
                    if any(k in l for k in ['settle_step', 'SETTLED_LOSS', 'combo_']):
                        print(f"{rel}:L{idx}: {l.strip()[:100]}")
    except Exception:
        pass
