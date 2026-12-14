import glob, os

files = glob.glob('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/**/*.py', recursive=True)
for f in files:
    try:
        with open(f, 'r', encoding='utf-8', errors='ignore') as fp:
            c = fp.read()
            if 'GEMINI_' in c or 'get_gemini_api_key' in c or 'generativelanguage.googleapis.com' in c:
                rel = os.path.relpath(f, 'C:/Users/Vill3/Desktop/kalshi-ai-trader')
                print(f"File: {rel}")
                for idx, l in enumerate(c.splitlines()):
                    if any(k in l for k in ['GEMINI_', 'get_gemini_api_key', 'generativelanguage.googleapis.com']):
                        print(f"  L{idx+1}: {l.strip()[:100]}")
    except Exception as e:
        pass
